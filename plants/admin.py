from django.contrib import admin, messages
from django.shortcuts import redirect, render
from django.urls import path
from .models import Plant, Disease, Treatment
from .services import import_plants_from_csv

class TreatmentInline(admin.StackedInline):
    model = Treatment
    extra = 1

@admin.register(Plant)
class PlantAdmin(admin.ModelAdmin):
    list_display = ('name_ur', 'name_en', 'scientific_name', 'category', 'watering_interval_days', 'is_indoor_suitable')
    list_filter = ('category', 'is_indoor_suitable', 'sunlight_requirement')
    search_fields = ('name_en', 'name_ur', 'name_roman', 'scientific_name')
    change_list_template = 'admin/plants/plant/change_list.html'

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('import-csv/', self.admin_site.admin_view(self.import_csv_view), name='plants_plant_import_csv'),
        ]
        return custom_urls + urls

    def import_csv_view(self, request):
        if request.method == 'POST' and request.FILES.get('csv_file'):
            csv_file = request.FILES['csv_file']
            try:
                stats = import_plants_from_csv(csv_file)
                self.message_user(
                    request,
                    f"CSV import successful: {stats['created']} created, {stats['updated']} updated, {stats['skipped']} skipped.",
                    level=messages.SUCCESS,
                )
            except Exception as exc:
                self.message_user(request, f"CSV import failed: {exc}", level=messages.ERROR)
            return redirect('..')
        return render(request, 'admin/plants/plant/import_csv.html', {'title': 'Import Plants CSV'})

@admin.register(Disease)
class DiseaseAdmin(admin.ModelAdmin):
    list_display = ('name_ur', 'name_en', 'severity_level', 'scientific_name')
    list_filter = ('severity_level',)
    search_fields = ('name_en', 'name_ur', 'symptoms_en', 'symptoms_ur')
    inlines = [TreatmentInline]

@admin.register(Treatment)
class TreatmentAdmin(admin.ModelAdmin):
    list_display = ('title_ur', 'disease', 'treatment_type')
    list_filter = ('treatment_type',)
    search_fields = ('title_en', 'title_ur', 'instructions_ur')
