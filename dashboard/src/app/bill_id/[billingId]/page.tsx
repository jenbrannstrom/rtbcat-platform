"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { ConfigBreakdownPanel } from "@/components/rtb/config-breakdown-panel";
import { PretargetingSettingsEditor } from "@/components/rtb/pretargeting-settings-editor";
import { useAccount } from "@/contexts/account-context";
import { useTranslation } from "@/contexts/i18n-context";
import { toBuyerScopedPath } from "@/lib/buyer-routes";

export default function PretargetingBillingDetailPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const { selectedBuyerId } = useAccount();
  const { t } = useTranslation();

  const billingId = typeof params?.billingId === "string" ? params.billingId : "";
  const buyerIdFromParams = typeof params?.buyerId === "string" ? params.buyerId : null;
  const windowDays = Number(searchParams.get("days"));
  const days = Number.isInteger(windowDays) && windowDays > 0 && windowDays <= 30 ? windowDays : 7;
  const base = toBuyerScopedPath(
    `/bill_id/${encodeURIComponent(billingId)}`,
    buyerIdFromParams || selectedBuyerId,
  );
  const backHref = toBuyerScopedPath("/", buyerIdFromParams || selectedBuyerId) + `?days=${days}`;

  const requestedTab = searchParams.get("tab");
  const initialTab = requestedTab === "publishers" ? "publishers" : "settings";

  if (!billingId) {
    return (
      <div className="p-6">
        <div className="rounded-sm border bg-white p-6 text-sm text-gray-500">
          {t.pretargeting.missingConfigId}
        </div>
      </div>
    );
  }

  return (
    <div className="p-6 space-y-4">
      <div className="flex items-center justify-between gap-3">
        <Link
          href={backHref}
          className="inline-flex items-center gap-2 text-sm text-gray-600 hover:text-gray-900"
        >
          <ArrowLeft className="h-4 w-4" />
          {t.pretargeting.backToConfigs}
        </Link>
        <span className="text-xs text-gray-500 font-mono">{billingId}</span>
      </div>
      <nav className="flex gap-4 border-b text-sm">
        {["investigate", "settings", "publishers"].map((tab) => (
          <Link
            key={tab}
            href={`${base}?days=${days}&tab=${tab}`}
            className={
              (requestedTab || "investigate") === tab
                ? "border-b-2 border-blue-600 pb-2 font-semibold text-blue-700"
                : "pb-2 text-gray-600"
            }
          >
            {tab === "investigate" ? "Spend and delivery" : tab === "settings" ? "Settings" : "Publishers"}
          </Link>
        ))}
      </nav>
      {requestedTab !== "settings" && requestedTab !== "publishers" ? (
        (!buyerIdFromParams || buyerIdFromParams === selectedBuyerId) && (
          <ConfigBreakdownPanel key={billingId} billing_id={billingId} days={days} isExpanded reviewOnly />
        )
      ) : (
        <PretargetingSettingsEditor key={initialTab} billing_id={billingId} initialTab={initialTab} />
      )}
    </div>
  );
}
