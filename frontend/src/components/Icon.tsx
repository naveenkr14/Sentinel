import { HugeiconsIcon } from "@hugeicons/react";
import {
  AlertCircleIcon, Alert02Icon, ArrowDown01Icon, ArrowLeft01Icon,
  ArrowRight01Icon, ArrowRight02Icon, ArrowUp01Icon, CheckmarkCircle02Icon,
  CheckmarkCircle01Icon, DashboardSquare01Icon, File01Icon, Folder01Icon,
  InformationCircleIcon, InboxIcon, Loading03Icon, Logout01Icon,
  Search01Icon, Settings02Icon, Shield01Icon, Analytics01Icon,
  Cancel01Icon, RefreshIcon, TransactionHistoryIcon, FlashIcon, UserCircleIcon,
  AnalyticsUpIcon, Audit01Icon, ChartEvaluationIcon, CreditCardValidationIcon,
  Invoice03Icon, PaymentSuccessIcon, ShieldEnergyIcon,
} from "@hugeicons/core-free-icons";

const icons = {
  alert: AlertCircleIcon, warning: Alert02Icon, down: ArrowDown01Icon,
  left: ArrowLeft01Icon, right: ArrowRight01Icon, next: ArrowRight02Icon,
  up: ArrowUp01Icon, check: CheckmarkCircle02Icon, allow: CheckmarkCircle01Icon,
  dashboard: DashboardSquare01Icon, file: File01Icon, folder: Folder01Icon,
  info: InformationCircleIcon, inbox: InboxIcon, loading: Loading03Icon,
  logout: Logout01Icon, search: Search01Icon, settings: Settings02Icon,
  shield: Shield01Icon, metrics: Analytics01Icon, close: Cancel01Icon,
  refresh: RefreshIcon, queue: TransactionHistoryIcon, flash: FlashIcon,
  user: UserCircleIcon,
  paymentLedger: Invoice03Icon, paymentReview: Audit01Icon, blockRecommendation: ShieldEnergyIcon,
  approvedPayment: PaymentSuccessIcon, paymentCheck: CreditCardValidationIcon,
  modelEvaluation: ChartEvaluationIcon, analyticsUp: AnalyticsUpIcon,
};

export type IconName = keyof typeof icons;

export default function Icon({ name, size = 18, className }: { name: IconName; size?: number; className?: string }) {
  return <HugeiconsIcon icon={icons[name]} size={size} strokeWidth={1.65} className={className} aria-hidden="true" focusable="false" />;
}
