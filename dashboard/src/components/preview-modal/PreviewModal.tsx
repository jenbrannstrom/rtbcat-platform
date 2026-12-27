"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { X, ExternalLink, Loader2, FileCode, RefreshCw, AlertTriangle } from "lucide-react";
import type {
  Creative,
  CreativeDestinationCandidate,
  CreativeDestinationDiagnostics,
  CreativePerformanceSummary,
} from "@/types/api";
import { cn, getStatusColor, getFormatLabel } from "@/lib/utils";
import { getCreative, getCreativeDestinationDiagnostics, getCreativeLive } from "@/lib/api";
import {
  parseDestinationUrls,
  extractClickDestinationsFromHtmlSnippet,
  getGoogleAuthBuyersUrl,
  extractBuyerIdFromName,
  type UrlLabelLocalizer,
} from "@/lib/url-utils";
import { toBuyerScopedPath } from "@/lib/buyer-routes";
import { useTranslation } from "@/contexts/i18n-context";

import { extractTrackingParams } from "./utils";
import { CreativeThumb } from "@/components/creative-thumb";
import { PlacementReview, type ReviewConfig } from "./PlacementReview";
import { CopyButton } from "./SharedComponents";
import { VideoPreviewPlayer, HtmlPreviewFrame, NativePreviewCard } from "./PreviewRenderers";
import { LanguageSection } from "./LanguageSection";
import { GeoLinguisticSection } from "./GeoLinguisticSection";

interface PreviewModalProps {
  creative?: Creative;
  creativeId?: string;
  performance?: CreativePerformanceSummary;
  days?: number;
  config?: ReviewConfig;
  targetCountryCodes?: string[];
  onCreativeUpdate?: (creative: Creative) => void;
  onClose: () => void;
}

/**
 * Main preview modal component for displaying creative details.
 */
export function PreviewModal({
  creative: initialCreative,
  creativeId,
  performance,
  days = 7,
  config,
  targetCountryCodes,
  onCreativeUpdate,
  onClose,
}: PreviewModalProps) {
  const { t, language } = useTranslation();
  const initialCreativeId = initialCreative?.id ?? creativeId;
  const [creative, setCreative] = useState<Creative | null>(initialCreative ?? null);
  const [isLoadingFull, setIsLoadingFull] = useState(false);
  const [isLoadingDestinationDiagnostics, setIsLoadingDestinationDiagnostics] = useState(false);
  const [destinationDiagnostics, setDestinationDiagnostics] = useState<CreativeDestinationDiagnostics | null>(null);
  const [destinationDiagnosticsError, setDestinationDiagnosticsError] = useState<string | null>(null);
  const [previewSource, setPreviewSource] = useState<"live" | "cache" | null>(null);
  const [previewMessage, setPreviewMessage] = useState<string | null>(null);
  const [showHtmlCode, setShowHtmlCode] = useState(false);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [isRefetchingLive, setIsRefetchingLive] = useState(false);
  const onCreativeUpdateRef = useRef(onCreativeUpdate);
  const previewRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    onCreativeUpdateRef.current = onCreativeUpdate;
  }, [onCreativeUpdate]);

  useEffect(() => {
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleEsc);
    return () => window.removeEventListener("keydown", handleEsc);
  }, [onClose]);

  // Render cached DB data first. Live Google refresh is explicit via the refresh button.
  useEffect(() => {
    if (!initialCreativeId) return;
    if (initialCreative) {
      setCreative(initialCreative);
      setPreviewSource((initialCreative.data_source?.source || "cache") as "live" | "cache");
      setPreviewMessage(null);
      return;
    }

    setIsLoadingFull(true);
    getCreative(initialCreativeId)
      .then((fullCreative) => {
        setCreative(fullCreative);
        onCreativeUpdateRef.current?.(fullCreative);
        setPreviewSource("cache");
        setPreviewMessage(null);
      })
      .catch((err) => {
        console.error("Failed to fetch cached creative:", err);
        setPreviewMessage(t.creatives.creativePreviewUnavailable);
      })
      .finally(() => setIsLoadingFull(false));
  }, [initialCreative, initialCreativeId, t.creatives.creativePreviewUnavailable]);

  useEffect(() => {
    if (!initialCreativeId) return;
    let cancelled = false;
    setDestinationDiagnostics(null);
    setIsLoadingDestinationDiagnostics(true);
    setDestinationDiagnosticsError(null);
    getCreativeDestinationDiagnostics(initialCreativeId)
      .then((diagnostics) => {
        if (!cancelled) {
          setDestinationDiagnostics(diagnostics);
        }
      })
      .catch((err) => {
        console.error("Failed to load destination diagnostics:", err);
        if (!cancelled) {
          setDestinationDiagnostics(null);
          setDestinationDiagnosticsError("Destination diagnostics unavailable");
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoadingDestinationDiagnostics(false);
      });
    return () => {
      cancelled = true;
    };
  }, [initialCreativeId, refreshVersion]);

  const refetchLive = async () => {
    if (!initialCreativeId) return;
    setIsRefetchingLive(true);
    try {
      const resp = await getCreativeLive(initialCreativeId, {
        allowCacheFallback: false,
        refreshCache: true,
        days,
      });
      setCreative(resp.creative);
      setRefreshVersion((n) => n + 1);
      onCreativeUpdateRef.current?.(resp.creative);
      setPreviewSource(resp.source);
      setPreviewMessage(resp.message);
    } catch (err) {
      console.error("Live refetch failed:", err);
      setPreviewMessage(t.previewModal.liveRefetchFailedShowingCached);
      setPreviewSource("cache");
    } finally {
      setIsRefetchingLive(false);
    }
  };

  if (!creative || !initialCreativeId) {
    return (
      <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
        <div className="bg-white rounded-lg shadow-xl w-full max-w-lg p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm text-gray-600">
              {isLoadingFull && <Loader2 className="h-4 w-4 animate-spin" />}
              {isLoadingFull ? t.creatives.loadingCreativePreview : t.creatives.creativePreviewUnavailable}
            </div>
            <button onClick={onClose} aria-label={t.common.close} className="p-1 hover:bg-gray-100 rounded-sm">
              <X className="h-5 w-5" />
            </button>
          </div>
          {previewMessage && <div className="mt-3 text-sm text-red-700">{previewMessage}</div>}
        </div>
      </div>
    );
  }

  // Extract data from raw_data
  const rawData = (creative as unknown as { raw_data?: Record<string, unknown> }).raw_data;
  const rejectionReason = rawData?.rejectionReason as string | undefined;
  const declaredUrls = rawData?.declaredClickThroughUrls as string[] | undefined;
  const appName = rawData?.appName as string | undefined;
  const bundleId = rawData?.bundleId as string | undefined;

  // Google Console URL
  const buyerId = creative.buyer_id || extractBuyerIdFromName(creative.name);
  const googleUrl = buyerId ? getGoogleAuthBuyersUrl(buyerId, creative.id) : null;
  const creativesPageHref = `${toBuyerScopedPath("/creatives", buyerId)}?search=${encodeURIComponent(creative.id)}`;

  // Parse URLs and tracking params
  const htmlSnippet = creative.html?.snippet || "";
  const htmlClickDestinations = extractClickDestinationsFromHtmlSnippet(htmlSnippet);
  const destinationCandidates = [
    creative.resolved_destination_url || creative.final_url,
    ...(declaredUrls || []),
    ...htmlClickDestinations,
  ]
    .filter(Boolean)
    .join(" ");
  const allRawUrls = [destinationCandidates, htmlSnippet].filter(Boolean).join(" ");
  const urlLabelLocalizer: UrlLabelLocalizer = {
    labels: {
      play_store: t.previewModal.urlLabelGooglePlayStore,
      app_store: t.previewModal.urlLabelAppleAppStore,
      appsflyer: t.previewModal.urlLabelAppsFlyer,
      adjust: t.previewModal.urlLabelAdjust,
      branch: t.previewModal.urlLabelBranch,
      kochava: t.previewModal.urlLabelKochava,
      doubleclick: t.previewModal.urlLabelDoubleClickTracker,
      tracking_pixel: t.previewModal.urlLabelTrackingPixel,
      landing_page: t.previewModal.urlLabelLandingPage,
    },
    tooltips: {
      play_store: t.previewModal.urlTooltipStoreInstallDestination,
      app_store: t.previewModal.urlTooltipStoreInstallDestination,
      appsflyer: t.previewModal.urlTooltipAttributionPlatform,
      adjust: t.previewModal.urlTooltipAttributionPlatform,
      branch: t.previewModal.urlTooltipAttributionPlatform,
      kochava: t.previewModal.urlTooltipAttributionPlatform,
      doubleclick: t.previewModal.urlTooltipDoubleClickTracker,
      tracking_pixel: t.previewModal.urlTooltipTrackingPixel,
      landing_page: t.previewModal.urlTooltipLandingPage,
    },
  };
  const destinationUrls = parseDestinationUrls(destinationCandidates, urlLabelLocalizer);
  const parsedUrls =
    destinationUrls.length > 0
      ? destinationUrls
      : parseDestinationUrls(allRawUrls, urlLabelLocalizer);
  const primaryDestinationUrl = destinationUrls.find((u) => u.isPrimary)?.url;
  const domain = parsedUrls.find((u) => u.isPrimary)?.domain;
  const title = creative.advertiser_name || domain || appName || t.previewModal.creativeDetails;
  const trackingParams = extractTrackingParams(creative.final_url);
  const hasTrackingParams = Object.keys(trackingParams).length > 0;
  const effectiveSource = (creative.data_source?.source || previewSource || "cache") as "live" | "cache";
  const isStaleCache = effectiveSource === "cache" && !!creative.data_source?.is_stale;
  const staleHours = creative.data_source?.stale_age_hours;
  const staleThreshold = creative.data_source?.stale_threshold_hours;
  const cachedRowCreatedAt = creative.first_seen_at || creative.created_at;

  const formatTimestamp = (value?: string | null): string => {
    if (!value) return t.common.none;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return new Intl.DateTimeFormat(language, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  };

  const formatApprovalStatus = (status?: string | null): string => {
    if (!status) return t.common.none;
    switch (status.toLowerCase()) {
      case "approved":
        return t.previewModal.approvalApproved;
      case "disapproved":
        return t.previewModal.approvalDisapproved;
      case "pending_review":
        return t.previewModal.approvalPendingReview;
      case "under_review":
        return t.previewModal.approvalUnderReview;
      case "not_reviewed":
        return t.previewModal.approvalNotReviewed;
      default:
        return status.replace(/_/g, " ");
    }
  };

  const formatDestinationSource = (source: string): string => {
    switch (source) {
      case "final_url":
        return "Final URL";
      case "display_url":
        return "Display URL";
      case "declared_click_through_url":
        return "Declared click URL";
      case "native_click_link_url":
        return "Native click URL";
      case "html_snippet":
        return "HTML snippet";
      default:
        return source.replace(/_/g, " ");
    }
  };

  const formatDestinationReason = (reason?: string | null): string => {
    switch (reason) {
      case "contains_click_macro":
        return "Contains unresolved click macro";
      case "asset_url":
        return "Asset URL (image/video/script)";
      case "unsupported_scheme":
        return "Unsupported URL scheme";
      case "missing_host":
        return "Missing host";
      case "invalid_url":
        return "Invalid URL";
      case "empty":
        return "Empty";
      case "duplicate":
        return "Duplicate of earlier eligible destination";
      default:
        return reason || "Unknown";
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/60" onClick={onClose} />

      {/* Modal */}
      <div role="dialog" aria-modal="true" aria-labelledby="creative-title" className="relative bg-white rounded-lg shadow-xl max-w-3xl w-full mx-4 max-h-[90vh] overflow-hidden flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b shrink-0">
          <button className="mr-3 hidden w-20 shrink-0 overflow-hidden rounded-md sm:block" aria-label="Show creative preview"
            onClick={() => {
              const preview = previewRef.current;
              if (preview) { preview.open = true; preview.scrollIntoView({ block: "nearest" }); }
            }}>
            <CreativeThumb creative={creative} size="sm" showSourceBadge={false}/>
          </button>
          <div className="min-w-0 flex-1">
            <h2 id="creative-title" className="truncate text-lg font-semibold text-gray-900" title={title}>{title}</h2>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span>{getFormatLabel(creative.format)} {creative.width && creative.height ? `${creative.width}×${creative.height}` : ""}</span>
              <span className={cn("badge", getStatusColor(creative.approval_status || ""))}>{formatApprovalStatus(creative.approval_status)}</span>
              <span className="max-w-36 truncate font-mono text-gray-500" title={creative.id}>#{creative.id}</span>
              <CopyButton text={creative.id} className="shrink-0" />
              <span
                className={cn(
                  "text-[10px] px-1.5 py-0.5 rounded-sm border",
                  effectiveSource === "live"
                    ? "bg-green-100 text-green-700 border-green-200"
                    : "bg-amber-100 text-amber-700 border-amber-200"
                )}
              >
                {effectiveSource === "live" ? t.previewModal.liveBadge : t.previewModal.cachedBadge}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-3">
              {googleUrl && (
                <a
                  href={googleUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-primary-600 hover:text-primary-700"
                >
                  <ExternalLink className="h-3 w-3" />
                  {t.previewModal.viewInGoogleConsole}
                </a>
              )}
              <Link
                href={creativesPageHref}
                className="inline-flex items-center gap-1 text-xs text-gray-600 hover:text-gray-900"
              >
                <ExternalLink className="h-3 w-3" />
                {t.creatives.viewCreative}
              </Link>
              {buyerId && (
                <span className="text-xs text-gray-400">
                  {t.previewModal.buyerId}: {buyerId}
                </span>
              )}
            </div>
          </div>
          <button onClick={onClose} aria-label={t.common.close} className="ml-4 p-2 hover:bg-gray-100 rounded-full shrink-0">
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Scrollable content */}
        <div className="overflow-y-auto flex-1">
          <PlacementReview creative={creative} days={days} config={config} performance={performance} diagnostics={destinationDiagnostics}/>
          <details ref={previewRef} className="border-t">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium">Creative preview and source</summary>
          {/* Preview Area */}
          <div className="bg-gray-50">
            {creative.format === "VIDEO" && <VideoPreviewPlayer creative={creative} />}
            {creative.format === "HTML" &&
              (isLoadingFull ? (
                <div className="flex items-center justify-center h-48 bg-gray-100 text-gray-500">
                  <Loader2 className="h-6 w-6 animate-spin mr-2" />
                  {t.previewModal.loadingHtmlPreview}
                </div>
              ) : (
                <HtmlPreviewFrame
                  creative={creative}
                  destinationUrl={primaryDestinationUrl}
                />
              ))}
            {creative.format === "NATIVE" && (
              <div className="p-4">
                <NativePreviewCard creative={creative} />
              </div>
            )}
            {!["VIDEO", "HTML", "NATIVE"].includes(creative.format) && (
              <div className="flex items-center justify-center h-48 bg-gray-100 text-gray-400">
                {t.previewModal.previewNotAvailableForFormat.replace("{format}", creative.format)}
              </div>
            )}
          </div>
          {(previewSource || previewMessage || isStaleCache) && (
            <div className={cn(
              "px-4 py-2 text-xs border-b",
              effectiveSource === "live"
                ? "bg-green-50 text-green-700 border-green-100"
                : "bg-amber-50 text-amber-700 border-amber-100"
            )}>
              {effectiveSource === "live" ? t.previewModal.sourceLiveApi : t.previewModal.sourceCachedSnapshot}
              {isStaleCache && (
                <span className="ml-2 inline-flex items-center gap-1">
                  <AlertTriangle className="h-3 w-3" />
                  {t.previewModal.cacheIsStale}
                  {staleHours ? ` (${Math.round(staleHours)}${t.previewModal.hoursAbbrev} ${t.previewModal.oldLabel}` : ""}
                  {staleThreshold ? `, ${t.previewModal.thresholdLabel} ${staleThreshold}${t.previewModal.hoursAbbrev})` : staleHours ? ")" : ""}
                </span>
              )}
              {previewMessage ? ` ${previewMessage}` : ""}
              {effectiveSource === "cache" && (
                <button
                  type="button"
                  onClick={refetchLive}
                  disabled={isRefetchingLive}
                  className="ml-3 inline-flex items-center gap-1 rounded-sm border border-amber-300 bg-white px-2 py-0.5 text-amber-700 hover:bg-amber-50 disabled:opacity-60"
                >
                  {isRefetchingLive ? (
                    <>
                      <Loader2 className="h-3 w-3 animate-spin" />
                      {t.previewModal.refetching}
                    </>
                  ) : (
                    <>
                      <RefreshCw className="h-3 w-3" />
                      {t.previewModal.refetchLive}
                    </>
                  )}
                </button>
              )}
            </div>
          )}

          {creative.format === "HTML" && (
            <div className="p-4 border-b">
              <div className="bg-gray-50 rounded-lg p-3">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide inline-flex items-center gap-1.5">
                    <FileCode className="h-3 w-3" />
                    {t.previewModal.htmlSnippet}
                  </h4>
                  {creative.html?.snippet && <CopyButton text={creative.html.snippet} />}
                </div>
                {creative.html?.snippet ? (
                  <div className="mt-2">
                    <button
                      type="button"
                      onClick={() => setShowHtmlCode((v) => !v)}
                      className="text-xs text-blue-600 hover:text-blue-800"
                    >
                      {showHtmlCode ? t.previewModal.hideHtml : t.previewModal.showHtml}
                    </button>
                    {showHtmlCode && (
                      <pre className="mt-2 whitespace-pre-wrap break-all rounded-sm border bg-white p-2 text-[11px] text-gray-700">
                        {creative.html.snippet}
                      </pre>
                    )}
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-gray-400 italic">{t.previewModal.noHtmlSnippetAvailable}</p>
                )}
              </div>
            </div>
          )}

          </details>
          <details className="border-t">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium">{t.previewModal.languageAndCountry} · {creative.detected_language || t.previewModal.notAnalyzed}</summary>
          {/* Language + Country */}
          <div className="p-4 border-b">
            <LanguageSection
              days={days}
              creative={creative}
              targetCountryCodes={targetCountryCodes}
              onLanguageUpdate={(language, languageCode) => {
                setCreative((prev) => {
                  if (!prev) return prev;
                  const nextCreative = {
                    ...prev,
                    detected_language: language,
                    detected_language_code: languageCode,
                  };
                  onCreativeUpdateRef.current?.(nextCreative);
                  return nextCreative;
                });
              }}
            />
          </div>

          {/* Geo-Linguistic Mismatch Analysis */}
          <div className="p-4 border-b">
            <GeoLinguisticSection creativeId={creative.id} />
          </div>

          </details>
          <details className="border-t">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium">Destination, tracking and account details</summary>
            <div className="space-y-3 p-4">
              {/* Creative Details */}
              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
                  {t.previewModal.creativeDetails}
                </h4>
                <div className="space-y-2 text-sm">
                  <div className="flex justify-between">
                    <span className="text-gray-500">{t.previewModal.status}</span>
                    <span className={cn("badge", getStatusColor(creative.approval_status || ""))}>
                      {formatApprovalStatus(creative.approval_status)}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-gray-500">{t.previewModal.format}</span>
                    <span>
                      {getFormatLabel(creative.format)}
                      {creative.width && creative.height && ` (${creative.width}×${creative.height})`}
                    </span>
                  </div>
                  {cachedRowCreatedAt && (
                    <div className="flex justify-between gap-3">
                      <span className="text-gray-500">{t.previewModal.cachedRowCreated}</span>
                      <span className="text-right text-xs text-gray-700">{formatTimestamp(cachedRowCreatedAt)}</span>
                    </div>
                  )}
                  {rejectionReason && (
                    <div className="flex justify-between">
                      <span className="text-gray-500">{t.previewModal.rejection}</span>
                      <span className="text-red-600">{rejectionReason}</span>
                    </div>
                  )}
                  {creative.disapproval_reasons && creative.disapproval_reasons.length > 0 && (
                    <div>
                      <span className="text-gray-500 text-xs">{t.previewModal.disapprovalReasons}</span>
                      <div className="mt-1 space-y-1">
                        {creative.disapproval_reasons.map((r: { reason: string; details?: string }, i: number) => (
                          <div key={i} className="text-xs text-red-600 bg-red-50 px-2 py-1 rounded-sm">
                            {r.reason?.replace(/_/g, " ")}{r.details ? <>{" — "}<a href={r.details} target="_blank" rel="noopener noreferrer" className="text-blue-600 hover:underline">{t.previewModal.readMore}</a></> : ""}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  {creative.advertiser_name && (
                    <div className="flex justify-between">
                      <span className="text-gray-500">{t.previewModal.advertiser}</span>
                      <span>{creative.advertiser_name}</span>
                    </div>
                  )}
                  {appName && (
                    <div className="flex justify-between">
                      <span className="text-gray-500">{t.previewModal.appName}</span>
                      <span>{appName}</span>
                    </div>
                  )}
                </div>
              </div>

              {/* Technical IDs */}
              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
                  {t.previewModal.accountInfo}
                </h4>
                <div className="space-y-2 text-sm">
                  {creative.buyer_id && (
                    <div className="flex justify-between items-center">
                      <span className="text-gray-500">{t.previewModal.buyerId}</span>
                      <div className="flex items-center gap-1">
                        <span className="font-mono text-xs">{creative.buyer_id}</span>
                        <CopyButton text={creative.buyer_id} />
                      </div>
                    </div>
                  )}
                  {creative.seat_name && (
                    <div className="flex justify-between items-center">
                      <span className="text-gray-500">{t.previewModal.buyerName}</span>
                      <span className="text-xs text-gray-700">{creative.seat_name}</span>
                    </div>
                  )}
                  {bundleId && (
                    <div className="flex justify-between items-center">
                      <span className="text-gray-500">{t.previewModal.bundleId}</span>
                      <div className="flex items-center gap-1">
                        <span className="font-mono text-xs">{bundleId}</span>
                        <CopyButton text={bundleId} />
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* Destination URLs */}
              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
                  {t.previewModal.destination}
                </h4>
                {parsedUrls.length > 0 ? (
                  <div className="space-y-3">
                    {parsedUrls.slice(0, 4).map((url, i) => (
                      <div key={i} className="space-y-1">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-medium text-gray-500">{url.label}</span>
                          {url.isPrimary && destinationDiagnostics?.resolved_destination_url === url.url && (
                            <span className="text-[10px] bg-green-100 text-green-700 px-1.5 py-0.5 rounded-sm">{t.previewModal.primary}</span>
                          )}
                        </div>
                        <div className="flex items-start gap-2 min-w-0">
                          <a
                            href={url.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-primary-600 hover:text-primary-700 text-[11px] font-mono truncate leading-relaxed flex-1 min-w-0"
                            title={url.url}
                          >
                            {url.url}
                          </a>
                          <CopyButton text={url.url} className="shrink-0 mt-0.5" />
                        </div>
                      </div>
                    ))}
                    {parsedUrls.length > 4 && (
                      <div className="text-xs text-gray-400">
                        {t.previewModal.moreUrls.replace("{count}", String(parsedUrls.length - 4))}
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="text-sm text-gray-400 italic">{t.previewModal.noUrlsFound}</p>
                )}

                <div className="mt-4 border-t border-gray-200 pt-3">
                  <div className="flex items-center justify-between">
                    <h5 className="text-[11px] font-semibold uppercase tracking-wide text-gray-500">
                      Destination Diagnostics
                    </h5>
                    {destinationDiagnostics && (
                      <span className="text-[10px] text-gray-500">
                        Eligible {destinationDiagnostics.eligible_count}/{destinationDiagnostics.candidate_count}
                      </span>
                    )}
                  </div>

                  {isLoadingDestinationDiagnostics ? (
                    <div className="mt-2 inline-flex items-center gap-1 text-xs text-gray-500">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      Loading diagnostics...
                    </div>
                  ) : destinationDiagnosticsError ? (
                    <p className="mt-2 text-xs text-amber-700">{destinationDiagnosticsError}</p>
                  ) : destinationDiagnostics ? (
                    <div className="mt-2 space-y-2">
                      <div className="rounded-sm border border-gray-200 bg-white px-2 py-2">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[10px] font-medium text-gray-600">
                            Click-path macro compliance
                          </span>
                          <span
                            className={cn(
                              "text-[10px] px-1.5 py-0.5 rounded-sm",
                              destinationDiagnostics.has_click_macro
                                ? "bg-green-100 text-green-700"
                                : "bg-red-100 text-red-700"
                            )}
                          >
                            {destinationDiagnostics.has_click_macro ? "found" : "not found"}
                          </span>
                        </div>
                        <div className="mt-1 text-[10px] text-gray-500">
                          Based on known clickthrough fields and markup containers. Separate from payload-wide token detection.
                        </div>
                        {destinationDiagnostics.click_macro_tokens.length > 0 && (
                          <div className="mt-1 text-[10px] text-gray-600 break-all">
                            Click-path tokens: {destinationDiagnostics.click_macro_tokens.join(", ")}
                          </div>
                        )}
                        {destinationDiagnostics.has_payload_only_click_macro && (
                          <div className="mt-2 rounded-sm border border-amber-200 bg-amber-50 px-2 py-1.5 text-[10px] text-amber-800">
                            Raw payload tokens were found outside the detected click path.
                            {destinationDiagnostics.payload_click_macro_tokens.length > 0 && (
                              <span className="block break-all">
                                Payload tokens: {destinationDiagnostics.payload_click_macro_tokens.join(", ")}
                              </span>
                            )}
                          </div>
                        )}
                        {!destinationDiagnostics.has_payload_only_click_macro &&
                          destinationDiagnostics.has_payload_click_macro &&
                          destinationDiagnostics.payload_click_macro_tokens.length > 0 && (
                            <div className="mt-1 text-[10px] text-gray-500 break-all">
                              Raw payload tokens: {destinationDiagnostics.payload_click_macro_tokens.join(", ")}
                            </div>
                          )}
                      </div>

                      <div className="text-[11px] text-gray-700 break-all">
                        <span className="font-medium text-gray-500">Resolved:</span>{" "}
                        {destinationDiagnostics.resolved_destination_url || "(none)"}
                      </div>
                      <div className="space-y-1">
                        {destinationDiagnostics.candidates.map((candidate: CreativeDestinationCandidate, idx: number) => (
                          <div
                            key={`${candidate.source}-${idx}`}
                            className="rounded-sm border border-gray-200 bg-white px-2 py-1.5"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[10px] font-medium text-gray-600">
                                {formatDestinationSource(candidate.source)}
                              </span>
                              <span
                                className={cn(
                                  "text-[10px] px-1.5 py-0.5 rounded-sm",
                                  candidate.eligible
                                    ? "bg-green-100 text-green-700"
                                    : "bg-gray-100 text-gray-600"
                                )}
                              >
                                {candidate.eligible ? "eligible" : "rejected"}
                              </span>
                            </div>
                            <div className="mt-1 text-[10px] font-mono break-all text-gray-700">{candidate.url || "(empty)"}</div>
                            {!candidate.eligible && candidate.reason && (
                              <div className="mt-1 text-[10px] text-gray-500">
                                {formatDestinationReason(candidate.reason)}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <p className="mt-2 text-xs text-gray-400 italic">No diagnostics available</p>
                  )}
                </div>
              </div>

              {/* Tracking Parameters */}
              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
                  {t.previewModal.trackingParameters}
                </h4>
                {hasTrackingParams ? (
                  <div className="space-y-1 text-sm">
                    {Object.entries(trackingParams).map(([key, value]) => (
                      <div key={key} className="flex items-center justify-between gap-2 text-xs">
                        <span className="text-gray-500 font-mono shrink-0">{key}</span>
                        <div className="flex items-center gap-1 min-w-0">
                          <span className="text-gray-700 truncate" title={value}>
                            {value}
                          </span>
                          <CopyButton text={value} className="shrink-0" />
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-gray-400 italic">{t.previewModal.noTrackingParams}</p>
                )}
              </div>

            </div>
          </details>
        </div>
      </div>
    </div>
  );
}
