"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams, useRouter, usePathname } from "next/navigation";
import { BidFilteringSection } from "@/components/waste-analyzer/BidFilteringSection";
import { getBidFilteringAnalysis } from "@/lib/api/bid-filtering";
import { getSeats } from "@/lib/api";
import { useAccount } from "@/contexts/account-context";
import { useTranslation } from "@/contexts/i18n-context";
import { HelpLink } from "@/components/docs/help-link";

const PERIOD_OPTIONS = [
  { value: 7, label: "7 days" },
  { value: 14, label: "14 days" },
  { value: 30, label: "30 days" },
];

export default function BidFilteringQpsPage() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { selectedBuyerId, setSelectedBuyerId } = useAccount();
  const { t } = useTranslation();

  const initialDays = parseInt(searchParams.get("days") || "7", 10);
  const [days, setDays] = useState<number>(
    Number.isFinite(initialDays) && initialDays > 0 ? initialDays : 7
  );

  const { data: seats } = useQuery({
    queryKey: ["seats"],
    queryFn: () => getSeats({ active_only: true }),
  });

  useEffect(() => {
    if (!selectedBuyerId && seats && seats.length > 0) {
      setSelectedBuyerId(seats[0].buyer_id);
    }
  }, [selectedBuyerId, seats, setSelectedBuyerId]);

  const { data, isLoading, error } = useQuery({
    queryKey: ["qps-bid-filtering", days, selectedBuyerId],
    queryFn: () =>
      getBidFilteringAnalysis({
        days,
        buyer_id: selectedBuyerId || undefined,
      }),
    enabled: !!selectedBuyerId,
  });

  const seatName =
    seats?.find((seat) => seat.buyer_id === selectedBuyerId)?.display_name ||
    selectedBuyerId;

  const handleDaysChange = (newDays: number) => {
    setDays(newDays);
    const params = new URLSearchParams();
    params.set("days", String(newDays));
    const targetPath = pathname || "/qps/bid-filtering";
    router.replace(`${targetPath}?${params.toString()}`, { scroll: false });
  };

  return (
    <div className="p-8 max-w-7xl mx-auto">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
            {t.qpsNav.bidFiltering} <HelpLink chapter="04-analyzing-waste" />
          </h1>
          <p className="text-sm text-gray-500">
            {seatName ? `for ${seatName}` : t.common.loading}
          </p>
        </div>
        <select
          value={days}
          onChange={(e) => handleDaysChange(parseInt(e.target.value, 10))}
          className="border rounded-md px-2 py-1 text-sm"
        >
          {PERIOD_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      {error && (
        <p role="alert" className="mb-4 text-sm text-red-600">
          {error.message}
        </p>
      )}

      {isLoading ? (
        <div className="bg-white rounded-xl border border-gray-200 p-6">
          <div className="animate-pulse space-y-4">
            <div className="h-6 bg-gray-200 rounded-sm w-1/3" />
            <div className="h-32 bg-gray-100 rounded-sm" />
          </div>
        </div>
      ) : (
        <BidFilteringSection
          data={data}
          days={days}
          seatName={seatName || undefined}
        />
      )}
    </div>
  );
}
