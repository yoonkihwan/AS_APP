"""납품 거래처와 단가표의 경로를 모으고 견적·발주에 적용할 단가 조회를 제공한다."""

from django.urls import path

from . import catalog_parties as parties
from . import catalog_views as views
from .catalog_prices import active_prices
from .catalog_upload import price_paste

__all__ = ["active_prices", "urlpatterns"]

urlpatterns = [
    path("companies/", parties.companies, name="companies"),
    path("companies/customer/new/", parties.customer_new, name="customer_new"),
    path("companies/supplier/new/", parties.supplier_form, name="supplier_new"),
    path("companies/supplier/<int:pk>/", parties.supplier_form, name="supplier_edit"),
    path("items/", parties.items, name="items"),
    path("items/new/", parties.item_new, name="item_new"),
    path("prices/", views.prices, name="prices"),
    path("prices/add/", views.price_add, name="price_add"),
    path("prices/history/", views.price_history, name="price_history"),
    path("prices/paste/", price_paste, name="price_paste"),
    path("prices/<int:pk>/change/", views.price_edit, name="price_edit"),
    path("prices/<int:pk>/stop/", views.price_edit, {"stop": True}, name="price_stop"),
]
