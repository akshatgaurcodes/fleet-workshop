from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from workshop import api, views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("health/", views.health, name="health"),
    path("cron/reset-demo/", views.reset_demo, name="reset-demo"),
    path("favicon.ico", views.favicon),
    path("login/", views.WorkshopLoginView.as_view(), name="login"),
    path("login/demo/<str:username>/", views.demo_sign_in, name="demo-sign-in"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("vehicles/new/", views.register_vehicle, name="register-vehicle"),
    path("inventory/", views.inventory, name="inventory"),
    path("inventory/receive/", views.receive_inventory, name="receive-inventory"),
    path("work-orders/", views.work_order_list, name="work-order-list"),
    path("work-orders/new/", views.create_order, name="create-order"),
    path("work-orders/<int:order_id>/", views.order_detail, name="work-order-detail"),
    path(
        "work-orders/<int:order_id>/pending/", views.manage_pending_part, name="manage-pending-part"
    ),
    path(
        "work-orders/<int:order_id>/reserve/", views.reserve_order_part, name="reserve-order-part"
    ),
    path(
        "work-orders/<int:order_id>/status/", views.change_order_status, name="change-order-status"
    ),
    path("admin/password_change/", views.admin_password_change),
    path("admin/", admin.site.urls),
    path("api-auth/", include("rest_framework.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="api-schema"), name="api-docs"),
    path("api/vehicles/", api.VehicleListView.as_view()),
    path("api/vin-lookup/", api.VINLookupView.as_view()),
    path("api/work-orders/", api.WorkOrderListView.as_view()),
    path("api/work-orders/<int:order_id>/", api.WorkOrderDetailView.as_view()),
    path("api/work-orders/<int:order_id>/history/", api.WorkOrderHistoryView.as_view()),
    path("api/work-orders/<int:order_id>/reservations/", api.ReservationView.as_view()),
    path("api/work-orders/<int:order_id>/status/", api.WorkOrderStatusView.as_view()),
    path("api/parts/", api.StockListView.as_view()),
    path("api/parts/<int:pk>/", api.StockDetailView.as_view()),
]
