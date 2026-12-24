from app.models.user import User  # noqa: F401  — регистрирует модель в Base.metadata
from app.models.api_credential import ApiCredential  # noqa: F401
from app.models.product import Product, ProductPrice  # noqa: F401
from app.models.customer_price import CustomerPrice  # noqa: F401
from app.models.sync_run import SyncRun  # noqa: F401
from app.models.warehouse import ProductStock, Warehouse  # noqa: F401
from app.models.accrual import Accrual, AccrualDay, AccrualType  # noqa: F401
from app.models.promotion import (  # noqa: F401
    Promotion,
    PromotionPriceSnapshot,
    PromotionProduct,
    PromotionThresholdSnapshot,
)
from app.models.report import OzonDocument, Report, ReportFile  # noqa: F401
from app.models.user_settings import UserSettings  # noqa: F401
from app.models.product_cost import ProductCost  # noqa: F401
from app.models.tax_profile import TaxPlanFreeze, TaxProfile  # noqa: F401
from app.models.pnl_snapshot import PnLSnapshot  # noqa: F401
from app.models.sales_daily import SalesDaily  # noqa: F401
from app.models.ozon_balance import OzonBalanceDay, OzonPayoutSettings  # noqa: F401
from app.models.planning import (  # noqa: F401
    BudgetLine,
    CashCategory,
    CategorizationRule,
    MoneyAccount,
    MoneyAccountBalance,
    MoneyOperation,
    PlanMatchDismissal,
    PlannedOverride,
    PlannedPayment,
    PlanningSettings,
    RuleRun,
)
from app.models.bank import BankBalance, BankConnection, BankStatement, BankTransaction, MergeDismissal  # noqa: F401
from app.models.audit import AuditLog  # noqa: F401
from app.models.price_change import PriceChange  # noqa: F401
from app.models.posting import Posting, PostingItem, PostingSync  # noqa: F401
from app.models.anomaly import Anomaly  # noqa: F401
from app.models.notification import NotificationLog, NotificationSettings  # noqa: F401
from app.models.invite import Invite  # noqa: F401
from app.models.ozon_category import OzonCategory  # noqa: F401
from app.models.recommendation import RecommendationHide  # noqa: F401
from app.models.offer_alias import OfferAlias  # noqa: F401
from app.models.withdrawal import WithdrawalDecision  # noqa: F401
from app.models.supply import SupplyDraft, SupplyOrder, SupplyOrderEvent, SupplyOrderItem, SupplyPlan, SupplyPlanItem  # noqa: F401
from app.models.user_session import UserSession  # noqa: F401
from app.models.price_extras import ProductPriceExtras  # noqa: F401
from app.models.storage import StorageCost  # noqa: F401
from app.models.cluster_metrics import ClusterStockMetric, OzonSupplyRec, OzonSupplyRecSync  # noqa: F401
from app.models.supplier_lot import SupplierDocument, SupplierLot, SupplierLotLine, SupplierPayment  # noqa: F401
from app.models.traffic import (  # noqa: F401
    TrafficLink,
    TrafficLinkOpen,
    TrafficOrderRow,
    TrafficReport,
    TrafficSourceRow,
)
from app.models.discount import DiscountDecision, DiscountTask, DiscountTaskEvent  # noqa: F401
from app.models.referral import (  # noqa: F401
    ReferralAction,
    ReferralCode,
    ReferralEvent,
    ReferralParticipant,
    ReferralProgram,
    ReferralReward,
)
from app.models.limit_plan import LimitPlan, LimitPlanAction, LimitPlanStep, LimitPlanVersion  # noqa: F401
from app.models.promo_ladder import (  # noqa: F401
    PromoLadder,
    PromoLadderAction,
    PromoLadderStep,
    PromoLadderVersion,
)
