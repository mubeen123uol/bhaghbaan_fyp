import csv
from django.contrib import admin, messages
from django.db.models import Sum
from django.http import HttpResponse
from .models import Product, ProductImage, Order, OrderItem, CommissionSetting, CommissionLedger

class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1

class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0

@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('title', 'seller', 'category', 'price', 'stock_quantity', 'status', 'created_at')
    list_filter = ('category', 'status')
    search_fields = ('title', 'description', 'seller__business_name')
    inlines = [ProductImageInline]
    actions = ['approve_products', 'reject_products']

    def approve_products(self, request, queryset):
        queryset.update(status='APPROVED')
    approve_products.short_description = "Approve selected products"

    def reject_products(self, request, queryset):
        queryset.update(status='REJECTED')
    reject_products.short_description = "Reject selected products"

@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('id', 'buyer', 'status', 'shipping_city', 'subtotal', 'delivery_fee', 'total_amount', 'created_at')
    list_filter = ('status', 'shipping_city')
    search_fields = ('id', 'buyer__username', 'shipping_address', 'contact_phone')
    inlines = [OrderItemInline]

@admin.register(CommissionSetting)
class CommissionSettingAdmin(admin.ModelAdmin):
    list_display = ('commission_percentage', 'is_active', 'updated_at')

@admin.register(CommissionLedger)
class CommissionLedgerAdmin(admin.ModelAdmin):
    list_display = ('order', 'rate_applied', 'commission_amount', 'recorded_at')
    list_filter = ('rate_applied', 'recorded_at')
    actions = ['export_commission_report']

    def export_commission_report(self, request, queryset):
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="baghbaan_commission_report.csv"'
        writer = csv.writer(response)
        writer.writerow(['Order ID', 'Buyer', 'City', 'Order Status', 'Order Subtotal (Rs)', 'Rate (%)', 'Commission (Rs)', 'Recorded At'])
        for entry in queryset.select_related('order', 'order__buyer'):
            writer.writerow([
                entry.order.id,
                entry.order.buyer.username,
                entry.order.shipping_city,
                entry.order.status,
                entry.order.subtotal,
                entry.rate_applied,
                entry.commission_amount,
                entry.recorded_at.isoformat(),
            ])
        return response
    export_commission_report.short_description = "Export selected entries as CSV Commission Report"

    def changelist_view(self, request, extra_context=None):
        agg = CommissionLedger.objects.aggregate(total=Sum('commission_amount'))
        total_comm = agg['total'] or 0
        extra_context = extra_context or {}
        extra_context['title'] = f"Commission Report Ledger (Total Platform Commission: Rs {total_comm})"
        return super().changelist_view(request, extra_context=extra_context)
