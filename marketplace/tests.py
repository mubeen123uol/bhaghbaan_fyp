from django.test import TestCase
from decimal import Decimal
from accounts.models import User, SellerProfile
from marketplace.models import Product, Order, CommissionSetting, CommissionLedger
from marketplace.services import MarketplaceService

class MarketplaceTests(TestCase):
    def setUp(self):
        self.buyer = User.objects.create_user(username='test_buyer', password='password123', city='Lahore')
        self.seller_user = User.objects.create_user(username='test_seller_user', password='password123')
        self.seller_profile = SellerProfile.objects.create(
            user=self.seller_user,
            business_name="Test Nursery",
            shop_address="Mall Road, Lahore",
            contact_phone="03001112233",
            verification_status='VERIFIED'
        )
        self.product = Product.objects.create(
            seller=self.seller_profile,
            title="Neem Oil 500ml",
            price=Decimal('500.00'),
            stock_quantity=10,
            status='APPROVED'
        )
        CommissionSetting.objects.get_or_create(id=1, defaults={'commission_percentage': 10.0, 'is_active': True})

    def test_cod_order_creation_and_commission(self):
        cart_items = [{'product_id': self.product.id, 'quantity': 2}]
        order = MarketplaceService.create_cod_order(
            buyer=self.buyer,
            shipping_address="House 10, Lahore",
            shipping_city="Lahore",
            contact_phone="03001234567",
            cart_items=cart_items
        )

        # Subtotal: 500 * 2 = 1000, Delivery: 200, Total: 1200
        self.assertEqual(order.subtotal, Decimal('1000.00'))
        self.assertEqual(order.delivery_fee, Decimal('200.00'))
        self.assertEqual(order.total_amount, Decimal('1200.00'))
        self.assertEqual(order.status, 'PLACED')

        # Check stock decrement: 10 - 2 = 8
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 8)

        # Check Commission Ledger entry: 10% of 1000 = 100
        ledger = CommissionLedger.objects.get(order=order)
        self.assertEqual(ledger.rate_applied, 10.0)
        self.assertEqual(ledger.commission_amount, Decimal('100.00'))

    def test_order_status_progression(self):
        cart_items = [{'product_id': self.product.id, 'quantity': 1}]
        order = MarketplaceService.create_cod_order(
            buyer=self.buyer,
            shipping_address="Address",
            shipping_city="Lahore",
            contact_phone="0300",
            cart_items=cart_items
        )

        # Advance PLACED -> CONFIRMED
        MarketplaceService.update_order_status(order, 'CONFIRMED', self.seller_user)
        self.assertEqual(order.status, 'CONFIRMED')

        # Advance CONFIRMED -> SHIPPED
        MarketplaceService.update_order_status(order, 'SHIPPED', self.seller_user)
        self.assertEqual(order.status, 'SHIPPED')

        # Advance SHIPPED -> DELIVERED
        MarketplaceService.update_order_status(order, 'DELIVERED', self.seller_user)
        self.assertEqual(order.status, 'DELIVERED')

    def test_web_cart_checkout_cancellation_stock_restore_and_seller_rbac(self):
        from django.urls import reverse
        from django.core.exceptions import ValidationError

        pending_seller_user = User.objects.create_user(username='pending_seller', password='password123', role='SELLER')
        SellerProfile.objects.create(
            user=pending_seller_user,
            business_name='Pending Nursery',
            shop_address='Lahore',
            contact_phone='03009991111',
            verification_status='PENDING',
        )
        other_verified_seller_user = User.objects.create_user(username='other_seller', password='password123', role='SELLER')
        other_verified_profile = SellerProfile.objects.create(
            user=other_verified_seller_user,
            business_name='Other Verified Nursery',
            shop_address='Islamabad',
            contact_phone='03008881111',
            verification_status='VERIFIED',
        )

        # 1. Guest can browse catalog, view product, add to cart (invalid negative qty clamped to 1)
        resp_list = self.client.get(reverse('marketplace-products'), {'category': 'PLANTS'})
        self.assertEqual(resp_list.status_code, 200)
        self.client.post(reverse('add-to-cart', args=[self.product.id]), {'quantity': '-3'})
        cart_resp = self.client.get(reverse('cart'))
        self.assertEqual(cart_resp.status_code, 200)
        self.assertEqual(self.client.session['cart'][str(self.product.id)], 1)

        # 2. Buyer logs in & completes COD checkout via Web UI
        self.client.login(username='test_buyer', password='password123')
        resp_checkout = self.client.post(reverse('checkout'), {
            'shipping_address': 'House 22, Model Town',
            'shipping_city': 'Lahore',
            'contact_phone': '03001234567',
        })
        self.assertEqual(resp_checkout.status_code, 302)
        order = Order.objects.get(buyer=self.buyer)
        self.assertEqual(order.subtotal, Decimal('500.00'))
        self.assertEqual(order.total_amount, Decimal('700.00'))
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_quantity, 9)

        # Unrelated user cannot view buyer's order detail
        self.client.logout()
        self.client.login(username='other_seller', password='password123')
        self.assertRedirects(self.client.get(reverse('order-detail', args=[order.id])), reverse('order-list'))

        # Unrelated verified seller CANNOT mutate test_seller_user's order status
        self.client.post(reverse('seller-dashboard'), {
            'update_order_status': '1',
            'order_id': str(order.id),
            'new_status': 'CONFIRMED',
        })
        order.refresh_from_db()
        self.assertEqual(order.status, 'PLACED')

        # 3. Pending seller CANNOT publish APPROVED product via seller_dashboard
        self.client.logout()
        self.client.login(username='pending_seller', password='password123')
        self.client.post(reverse('seller-dashboard'), {
            'add_product': '1',
            'title': 'Unverified Item',
            'category': 'SEEDS',
            'description': 'Should not be auto-approved',
            'price': '200',
            'stock_quantity': '5',
        })
        self.assertFalse(Product.objects.filter(title='Unverified Item', status='APPROVED').exists())

        # 4. True seller cancels order -> restores stock from 9 back to 10
        self.client.logout()
        self.client.login(username='test_seller_user', password='password123')
        self.client.post(reverse('seller-dashboard'), {
            'update_order_status': '1',
            'order_id': str(order.id),
            'new_status': 'CANCELLED',
        })
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.status, 'CANCELLED')
        self.assertEqual(self.product.stock_quantity, 10)

    def test_fr_k5_admin_commission_ledger_csv_export(self):
        from marketplace.models import CommissionLedger
        admin_user = User.objects.create_superuser('mkt_admin', 'mktadmin@test.pk', 'admin123')
        order = MarketplaceService.create_cod_order(
            buyer=self.buyer,
            shipping_address='Gulberg',
            shipping_city='Lahore',
            contact_phone='0300',
            cart_items=[{'product_id': self.product.id, 'quantity': 2}],
        )
        ledger = CommissionLedger.objects.get(order=order)

        self.client.force_login(admin_user)
        changelist_resp = self.client.get('/admin/marketplace/commissionledger/')
        self.assertEqual(changelist_resp.status_code, 200)
        self.assertContains(changelist_resp, "Total Platform Commission")

        csv_resp = self.client.post('/admin/marketplace/commissionledger/', {
            'action': 'export_commission_report',
            '_selected_action': [str(ledger.id)],
        })
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn('text/csv', csv_resp['Content-Type'])
        self.assertIn(str(ledger.commission_amount), csv_resp.content.decode('utf-8'))
