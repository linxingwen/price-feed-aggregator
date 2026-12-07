"""URL configuration for modesens-etl-demo."""

from django.urls import path

from catalog import views

urlpatterns = [
    path("api/products/", views.product_list, name="product-list"),
    path("api/products/<str:sku>/", views.product_detail, name="product-detail"),
    path("api/etl/errors/", views.etl_errors, name="etl-errors"),
    path("api/etl/run/", views.etl_run, name="etl-run"),
]
