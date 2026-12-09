from rest_framework.routers import DefaultRouter

from .views import (
    ControlledMedicineViewSet,
    ControlledRegisterViewSet,
    ControlledStockCheckViewSet,
    DispenseRecordViewSet,
    DrugStockItemViewSet,
    ProductIngredientViewSet,
    StockAdjustmentViewSet,
    StockMovementViewSet,
    StockReceiptViewSet,
    StockTakeViewSet,
    StockTransferViewSet,
    StoreViewSet,
    SupplierReturnViewSet,
)

router = DefaultRouter()
router.register("pharmacy/stores", StoreViewSet, basename="pharmacy-store")
router.register("pharmacy/stock-items", DrugStockItemViewSet, basename="pharmacy-stock-item")
router.register(
    "pharmacy/stock-movements", StockMovementViewSet, basename="pharmacy-stock-movement"
)
router.register("pharmacy/receipts", StockReceiptViewSet, basename="pharmacy-receipt")
router.register("pharmacy/adjustments", StockAdjustmentViewSet, basename="pharmacy-adjustment")
router.register("pharmacy/returns", SupplierReturnViewSet, basename="pharmacy-return")
router.register(
    "pharmacy/product-ingredients", ProductIngredientViewSet, basename="pharmacy-product-ingredient"
)
router.register("pharmacy/transfers", StockTransferViewSet, basename="pharmacy-transfer")
router.register("pharmacy/stock-takes", StockTakeViewSet, basename="pharmacy-stock-take")
router.register("pharmacy/dispense", DispenseRecordViewSet, basename="pharmacy-dispense")

router.register(
    "pharmacy/controlled-medicines", ControlledMedicineViewSet, basename="pharmacy-controlled"
)
router.register(
    "pharmacy/controlled-checks", ControlledStockCheckViewSet, basename="pharmacy-controlled-check"
)
router.register(
    "pharmacy/controlled-register",
    ControlledRegisterViewSet,
    basename="pharmacy-controlled-register",
)

urlpatterns = router.urls
