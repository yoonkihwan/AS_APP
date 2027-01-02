"""납품 업무의 화면과 발행본 다운로드 경로다."""

from django.urls import path

from . import downloads, fulfillment, listing, quotes
from .catalog import urlpatterns as catalog_urls
from .closing import urlpatterns as closing_urls
from .issue_lists import urlpatterns as issue_urls
from .order_issues import order_issues
from .previews import urlpatterns as preview_urls
from .purchasing import urlpatterns as purchase_urls
from .revisions import urlpatterns as revision_urls

app_name = "delivery"
urlpatterns = [
    path("", listing.index, name="status"),
    path("quotes/", listing.index, {"drafts": True}, name="quotes"),
    path("quotes/new/", quotes.edit_quote, name="new"),
    path("quotes/items/", quotes.quote_items, name="quote_items"),
    path("<int:quote_id>/edit/", quotes.edit_quote, name="edit"),
    path("<int:quote_id>/", fulfillment.detail, name="detail"),
    path("<int:quote_id>/statement/", fulfillment.issue_statement, name="statement"),
    path("<int:pk>/quote.pdf", downloads.quote_file, name="quote_pdf"),
    path("statements/<int:pk>.pdf", downloads.statement_file, name="statement_pdf"),
    path("orders/<int:pk>.xlsx", downloads.order_file, name="order_excel"),
    path("orders/<int:pk>.pdf", downloads.order_file, {"printing": True}, name="order_print"),
    path("documents/orders/", order_issues, name="order_issues"),
    path("documents/orders/download/", downloads.selected_files, {"kind": "orders"}, name="selected_orders"),
    path("<int:pk>/orders.zip", downloads.order_files, name="orders_zip"),
    *catalog_urls, *purchase_urls, *revision_urls, *closing_urls, *preview_urls, *issue_urls,
]
