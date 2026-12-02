from django.test import TestCase
from django.urls import reverse
from plants.models import Plant, Disease, Treatment


class PlantEncyclopediaTests(TestCase):
    def setUp(self):
        self.rose = Plant.objects.create(
            name_en="Desi Gulab (Rose)",
            name_ur="دیسی گلاب",
            name_roman="Desi Gulab",
            scientific_name="Rosa damascena",
            category="ORNAMENTAL",
            description_en="Fragrant Pakistani rose.",
            description_ur="خوشبودار دیسی گلاب۔",
            watering_interval_days=2,
            fertilizer_interval_days=25,
            pruning_season="Winter",
            sunlight_requirement="Full Sun",
            is_indoor_suitable=False,
        )
        self.snake = Plant.objects.create(
            name_en="Snake Plant",
            name_ur="سانپ پودا",
            name_roman="Sansevieria",
            scientific_name="Dracaena trifasciata",
            category="INDOOR",
            description_en="Air purifying indoor plant.",
            description_ur="انڈور ہوا صاف کرنے والا پودا۔",
            watering_interval_days=10,
            fertilizer_interval_days=60,
            sunlight_requirement="Low to Bright Indirect",
            is_indoor_suitable=True,
        )
        self.disease = Disease.objects.create(
            name_en="Black Spot",
            name_ur="سیاہ دھبے",
            name_roman="Siyah Dhabbe",
            scientific_name="Diplocarpon rosae",
            symptoms_en="Dark circular spots on leaves.",
            symptoms_ur="پتوں پر سیاہ گول دھبے۔",
            severity_level="HIGH",
        )
        self.disease.plants.add(self.rose)
        Treatment.objects.create(
            disease=self.disease,
            treatment_type="ORGANIC",
            title_en="Neem Oil Spray",
            title_ur="نیم آئل اسپرے",
            instructions_en="Mix 5ml neem oil in 1L water.",
            instructions_ur="1 لیٹر پانی میں 5 ملی لیٹر نیم کا تیل ملائیں۔",
        )
        Treatment.objects.create(
            disease=self.disease,
            treatment_type="CHEMICAL",
            title_en="Mancozeb Spray",
            title_ur="مینکوزیب اسپرے",
            instructions_en="Spray 2g/L.",
            instructions_ur="2 گرام فی لیٹر اسپرے کریں۔",
        )

    def test_plant_list_renders_and_filters_by_query_and_category(self):
        resp_all = self.client.get(reverse('plant-list'))
        self.assertEqual(resp_all.status_code, 200)
        self.assertContains(resp_all, "Rosa damascena")
        self.assertContains(resp_all, "Dracaena trifasciata")

        resp_ur = self.client.get(reverse('plant-list'), {'q': 'گلاب'})
        self.assertEqual(resp_ur.status_code, 200)
        self.assertContains(resp_ur, "Rosa damascena")
        self.assertNotContains(resp_ur, "Dracaena trifasciata")

        resp_cat = self.client.get(reverse('plant-list'), {'category': 'INDOOR'})
        self.assertEqual(resp_cat.status_code, 200)
        self.assertContains(resp_cat, "Dracaena trifasciata")
        self.assertNotContains(resp_cat, "Rosa damascena")

    def test_plant_detail_shows_susceptible_diseases_and_dual_treatments(self):
        # Default Urdu mode shows Urdu titles
        resp_ur = self.client.get(reverse('plant-detail', args=[self.rose.id]))
        self.assertEqual(resp_ur.status_code, 200)
        self.assertContains(resp_ur, "نیم آئل اسپرے")
        self.assertContains(resp_ur, "مینکوزیب اسپرے")

        # English mode shows English titles
        self.client.get(reverse('set-language', args=['en']))
        resp_en = self.client.get(reverse('plant-detail', args=[self.rose.id]))
        self.assertEqual(resp_en.status_code, 200)
        self.assertContains(resp_en, "Black Spot")
        self.assertContains(resp_en, "Neem Oil Spray")
        self.assertContains(resp_en, "Mancozeb Spray")
