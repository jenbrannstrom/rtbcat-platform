"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Copy,
  KeyRound,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  X,
} from "lucide-react";

import { withAdminAuth } from "@/contexts/auth-context";
import { useTranslation } from "@/contexts/i18n-context";
import {
  AGENT_TOKEN_SCOPES,
  createAgentToken,
  deleteAgentToken,
  getAdminUsers,
  getAgentTokens,
  getSeats,
  getUserSeatPermissions,
  revokeAgentToken,
  type AdminUser,
  type AgentTokenRecord,
  type AgentTokenScope,
} from "@/lib/api";
import {
  MAX_AGENT_TOKEN_BUYER_IDS,
  validateAgentTokenMint,
  type AgentTokenMintErrors,
} from "@/lib/agent-token-validation";
import { cn } from "@/lib/utils";

const SCOPE_LABELS: Record<AgentTokenScope, string> = {
  "agent:stats:read": "Stats summaries and daily spend",
  "agent:creatives:read": "Creative search and details",
  "agent:creative-performance:read": "Batch creative performance",
  "agent:assets:read": "Creative asset references",
  "agent:evidence:import": "CSV uploads only. Requires admin access and one explicitly selected buyer.",
  "agent:publishers:read": "Publisher owners, managers and sales contacts",
};

const DEFAULT_SCOPE: AgentTokenScope = "agent:stats:read";
const IMPORT_SCOPE: AgentTokenScope = "agent:evidence:import";
const READ_SCOPES: AgentTokenScope[] = AGENT_TOKEN_SCOPES.filter(
  (scope) => scope !== IMPORT_SCOPE
);

function getTokenStatus(token: AgentTokenRecord): "active" | "revoked" | "expired" {
  if (!token.is_active || token.revoked_at) return "revoked";
  if (Date.parse(token.expires_at) <= Date.now()) return "expired";
  return "active";
}

function AgentTokensPage() {
  const queryClient = useQueryClient();
  const { language, t } = useTranslation();
  const [showMintDialog, setShowMintDialog] = useState(false);
  const [name, setName] = useState("");
  const [targetUserId, setTargetUserId] = useState("");
  const [selectedBuyerIds, setSelectedBuyerIds] = useState<string[]>([]);
  const [allGrantedBuyers, setAllGrantedBuyers] = useState(false);
  const [scopes, setScopes] = useState<AgentTokenScope[]>([DEFAULT_SCOPE]);
  const [lastReadScopes, setLastReadScopes] = useState<AgentTokenScope[]>([DEFAULT_SCOPE]);
  const [expiresInDays, setExpiresInDays] = useState("90");
  const [formErrors, setFormErrors] = useState<AgentTokenMintErrors>({});
  const [mintError, setMintError] = useState<string | null>(null);
  const [isMinting, setIsMinting] = useState(false);
  const [importOnly, setImportOnly] = useState(false);
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copiedValue, setCopiedValue] = useState<"token" | "config" | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<AgentTokenRecord | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<AgentTokenRecord | null>(null);

  const {
    data: tokenResponse,
    isLoading: tokensLoading,
    isError: tokensFailed,
    error: tokensError,
    refetch: refetchTokens,
  } = useQuery({
    queryKey: ["agent-tokens"],
    queryFn: getAgentTokens,
  });

  const {
    data: users = [],
    isLoading: usersLoading,
    isError: usersFailed,
    error: usersError,
  } = useQuery({
    queryKey: ["admin-users", { activeOnly: true }],
    queryFn: () => getAdminUsers({ active_only: true }),
    enabled: showMintDialog,
  });

  const {
    data: seats = [],
    isLoading: seatsLoading,
    isError: seatsFailed,
    error: seatsError,
  } = useQuery({
    queryKey: ["buyer-seats", { activeOnly: true }],
    queryFn: () => getSeats({ active_only: true }),
    enabled: showMintDialog,
  });

  const selectedUser = users.find((user) => user.id === targetUserId) ?? null;

  const {
    data: seatPermissions = [],
    isLoading: seatPermissionsLoading,
    isError: seatPermissionsFailed,
    error: seatPermissionsError,
  } = useQuery({
    queryKey: ["user-seat-permissions", targetUserId],
    queryFn: () => getUserSeatPermissions(targetUserId),
    enabled: showMintDialog && Boolean(targetUserId) && selectedUser?.role !== "sudo",
  });

  const grantedSeatPermissions = seatPermissions.filter((permission) => permission.active !== false);
  const availableBuyerIds = selectedUser?.role === "sudo"
    ? seats.map((seat) => seat.buyer_id)
    : grantedSeatPermissions.map((permission) => permission.buyer_id);
  const nonSudoUsers = users.filter((user) => user.role !== "sudo");
  const sudoUsers = users.filter((user) => user.role === "sudo");

  const revokeMutation = useMutation({
    mutationFn: revokeAgentToken,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["agent-tokens"], refetchType: "none" });
      await queryClient.refetchQueries({ queryKey: ["agent-tokens"], type: "active" });
      setRevokeTarget(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteAgentToken,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["agent-tokens"], refetchType: "none" });
      await queryClient.refetchQueries({ queryKey: ["agent-tokens"], type: "active" });
      setDeleteTarget(null);
    },
  });

  const resetMintForm = () => {
    setShowMintDialog(false);
    setName("");
    setTargetUserId("");
    setSelectedBuyerIds([]);
    setAllGrantedBuyers(false);
    setScopes([DEFAULT_SCOPE]);
    setLastReadScopes([DEFAULT_SCOPE]);
    setExpiresInDays("90");
    setFormErrors({});
    setMintError(null);
    setIsMinting(false);
  };

  const openMintDialog = () => {
    resetMintForm();
    setShowMintDialog(true);
  };

  const handleTargetUserChange = (userId: string) => {
    setTargetUserId(userId);
    setSelectedBuyerIds([]);
    setAllGrantedBuyers(false);
    setFormErrors((current) => ({ ...current, userId: undefined, buyerScope: undefined }));
    setMintError(null);
  };

  const isImportScope = scopes.includes(IMPORT_SCOPE);

  const handleSelectedBuyerChange = (optionBuyerId: string, checked: boolean) => {
    if (isImportScope) {
      setSelectedBuyerIds(checked ? [optionBuyerId] : []);
    } else {
      setSelectedBuyerIds((current) =>
        checked
          ? [...current, optionBuyerId]
          : current.filter((currentBuyerId) => currentBuyerId !== optionBuyerId)
      );
    }
    if (checked) {
      setAllGrantedBuyers(false);
    }
    setFormErrors((current) => ({ ...current, buyerScope: undefined }));
  };

  const handleScopeModeChange = (mode: "read" | "import") => {
    if (mode === "import") {
      setScopes([IMPORT_SCOPE]);
      setAllGrantedBuyers(false);
      setSelectedBuyerIds((current) => (current.length > 1 ? [current[0]] : current));
    } else {
      setScopes(lastReadScopes.length > 0 ? lastReadScopes : [DEFAULT_SCOPE]);
    }
    setFormErrors((current) => ({ ...current, scopes: undefined, buyerScope: undefined }));
  };

  const handleScopeChange = (scope: AgentTokenScope, checked: boolean) => {
    const next = !checked
      ? scopes.filter((currentScope) => currentScope !== scope)
      : scope === IMPORT_SCOPE
        ? [scope]
        : [...scopes.filter((s) => s !== IMPORT_SCOPE), scope];
    setScopes(next);
    if (!next.includes(IMPORT_SCOPE) && next.length > 0) {
      setLastReadScopes(next);
    }
    setFormErrors((current) => ({ ...current, scopes: undefined }));
  };

  const getBuyerLabel = (optionBuyerId: string) => {
    const seat = seats.find((candidate) => candidate.buyer_id === optionBuyerId);
    const permission = grantedSeatPermissions.find(
      (candidate) => candidate.buyer_id === optionBuyerId
    );
    const displayName = seat?.display_name || permission?.buyer_display_name;
    return displayName ? `${displayName} (${optionBuyerId})` : optionBuyerId;
  };

  const handleMint = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setMintError(null);

    const parsedExpiry = Number(expiresInDays);
    const singleBuyerId = !allGrantedBuyers && selectedBuyerIds.length === 1 ? selectedBuyerIds[0] : "";
    const multiBuyerIds = !allGrantedBuyers && selectedBuyerIds.length > 1 ? selectedBuyerIds : [];
    const errors = validateAgentTokenMint({
      name,
      userId: targetUserId,
      targetUserRole: selectedUser?.role ?? null,
      buyerId: singleBuyerId,
      buyerIds: multiBuyerIds,
      allGrantedBuyers,
      grantedBuyerIds: availableBuyerIds,
      scopes,
      expiresInDays: parsedExpiry,
    });
    setFormErrors(errors);
    if (Object.keys(errors).length > 0) return;

    setIsMinting(true);
    try {
      // Do not use a react-query mutation here: its cache must never retain plaintext.
      const created = await createAgentToken({
        name: name.trim(),
        user_id: targetUserId,
        ...(allGrantedBuyers
          ? { all_granted_buyers: true }
          : multiBuyerIds.length > 0
            ? { buyer_ids: multiBuyerIds }
            : { buyer_id: singleBuyerId }),
        scopes,
        expires_in_days: parsedExpiry,
      });
      setImportOnly(scopes.includes("agent:evidence:import"));
      setRevealedToken(created.token);
      resetMintForm();
      void queryClient.invalidateQueries({ queryKey: ["agent-tokens"] });
    } catch (error) {
      setMintError(error instanceof Error ? error.message : "Failed to mint agent token.");
      setIsMinting(false);
    }
  };

  const copyToClipboard = async (value: string, kind: "token" | "config") => {
    setCopyError(null);
    try {
      await navigator.clipboard.writeText(value);
      setCopiedValue(kind);
    } catch {
      setCopyError("Copy failed. Select the text and copy it manually.");
    }
  };

  const formatDate = (date: string | null) => {
    if (!date) return "Never";
    return new Date(date).toLocaleString(language, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  const tokenConfig = revealedToken
    ? JSON.stringify(
        {
          mcpServers: {
            rtbcat: {
              type: "streamable-http",
              url: "https://mcp.rtb.cat/mcp",
              headers: { Authorization: "Bearer ${RTBCAT_AGENT_TOKEN}" },
            },
          },
        },
        null,
        2
      )
    : "";

  const tokens = tokenResponse?.tokens ?? [];

  return (
    <div className="p-6 max-w-384 mx-auto">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
            <KeyRound className="h-6 w-6 text-primary-600" />
            Agent tokens
          </h1>
          <p className="mt-1 text-gray-600">
            Mint and revoke bearer tokens for outside agents. Plaintext is shown only once.
          </p>
        </div>
        <button
          type="button"
          onClick={openMintDialog}
          className="inline-flex items-center justify-center px-4 py-2 bg-primary-600 text-white rounded-lg hover:bg-primary-700 transition-colors"
        >
          <Plus className="h-5 w-5 mr-2" />
          Mint token
        </button>
      </div>

      <div className="bg-white rounded-xl shadow-xs border border-gray-200 overflow-hidden">
        {tokensLoading ? (
          <div className="p-12 text-center">
            <div className="w-8 h-8 border-4 border-primary-600 border-t-transparent rounded-full animate-spin mx-auto" />
            <p className="mt-4 text-gray-600">Loading agent tokens...</p>
          </div>
        ) : tokensFailed ? (
          <div className="p-12 text-center">
            <AlertCircle className="h-12 w-12 text-red-500 mx-auto mb-4" />
            <p className="font-medium text-gray-900">Unable to load agent tokens</p>
            <p className="mt-1 text-sm text-red-700">
              {tokensError instanceof Error ? tokensError.message : "Unknown error"}
            </p>
            <button
              type="button"
              onClick={() => refetchTokens()}
              className="mt-4 inline-flex items-center px-3 py-2 text-sm border border-gray-300 rounded-lg hover:bg-gray-50"
            >
              <RefreshCw className="h-4 w-4 mr-2" />
              Retry
            </button>
          </div>
        ) : tokens.length === 0 ? (
          <div className="p-12 text-center">
            <KeyRound className="h-12 w-12 text-gray-400 mx-auto mb-4" />
            <p className="font-medium text-gray-900">No agent tokens</p>
            <p className="mt-1 text-sm text-gray-600">
              Mint a token to connect an outside reporting agent.
            </p>
          </div>
        ) : (
          <div className="@container overflow-x-auto">
            <table className="block w-full text-left text-xs text-gray-600 [overflow-wrap:anywhere] @4xl:table @4xl:table-fixed">
              <thead className="hidden bg-gray-50 text-gray-500 @4xl:table-header-group">
                <tr>
                  <th className="w-[24%] px-3 py-2 font-medium">Token / identity</th>
                  <th className="w-[16%] px-3 py-2 font-medium">Buyer scope</th>
                  <th className="w-[20%] px-3 py-2 font-medium">Permissions</th>
                  <th className="px-3 py-2 font-medium">Activity</th>
                  <th className="w-36 px-3 py-2 text-right font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="block divide-y divide-gray-200 @4xl:table-row-group">
                {tokens.map((token) => {
                  const status = getTokenStatus(token);
                  const buyers = token.buyer_ids?.length
                    ? token.buyer_ids
                    : token.buyer_id ? [token.buyer_id] : [];
                  return (
                    <tr
                      key={token.id}
                      className={cn(
                        "grid grid-cols-[1fr_auto] gap-3 p-3 align-top hover:bg-gray-50 @4xl:table-row @4xl:p-0",
                        status !== "active" && "bg-gray-50/70"
                      )}
                    >
                      <td className="min-w-0 @4xl:p-3">
                        <div className="text-sm font-semibold text-gray-900">{token.name}</div>
                        <div>{token.user_email || token.user_id}</div>
                        <code className="text-gray-500">{token.token_prefix}</code>
                      </td>
                      <td className="col-span-2 @4xl:p-3">
                        <span className="font-medium @4xl:hidden">Buyer scope · </span>
                        {buyers.length > 3 ? (
                          <details>
                            <summary className="cursor-pointer text-primary-700">{buyers.length} buyers</summary>
                            <div className="mt-1 font-mono">{buyers.join(", ")}</div>
                          </details>
                        ) : buyers.length ? (
                          <span className="font-mono">{buyers.join(", ")}</span>
                        ) : "All granted seats"}
                      </td>
                      <td className="col-span-2 @4xl:p-3">
                        <details>
                          <summary className="cursor-pointer text-primary-700">
                            {token.scopes.includes("agent:evidence:import")
                              ? "CSV import only"
                              : `Read only · ${token.scopes.length} ${token.scopes.length === 1 ? "scope" : "scopes"}`}
                          </summary>
                          <ul className="mt-1 space-y-1 font-mono">
                            {token.scopes.map((scope) => <li key={scope}>{scope}</li>)}
                          </ul>
                        </details>
                      </td>
                      <td className="col-span-2 @4xl:p-3">
                        <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5">
                          <dt>Created</dt><dd>{formatDate(token.created_at)}</dd>
                          <dt>Expires</dt><dd>{formatDate(token.expires_at)}</dd>
                          <dt>Last used</dt><dd>{formatDate(token.last_used_at)}</dd>
                        </dl>
                      </td>
                      <td className="col-start-2 row-start-1 text-right @4xl:p-3">
                        <span className={cn(
                          "inline-flex rounded-full px-2 py-0.5 font-medium capitalize",
                          status === "active" && "bg-green-100 text-green-800",
                          status === "revoked" && "bg-red-100 text-red-800",
                          status === "expired" && "bg-amber-100 text-amber-800"
                        )}>
                          {status}
                        </span>
                        <div className="mt-1.5 flex items-center justify-end gap-3">
                          {status !== "revoked" && (
                            <button
                              type="button"
                              onClick={() => {
                                revokeMutation.reset();
                                setRevokeTarget(token);
                              }}
                              aria-label={`Revoke ${token.name}`}
                              className="py-1 font-medium text-amber-700 hover:text-amber-900"
                            >
                              Revoke
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => {
                              deleteMutation.reset();
                              setDeleteTarget(token);
                            }}
                            aria-label={`Delete ${token.name}`}
                            className="inline-flex items-center gap-1 py-1 font-medium text-red-600 hover:text-red-800"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {showMintDialog && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="mint-token-title"
            className="bg-white rounded-xl shadow-xl max-w-2xl w-full max-h-[90vh] flex flex-col"
          >
            <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200">
              <div>
                <h2 id="mint-token-title" className="text-xl font-semibold text-gray-900">
                  Mint agent token
                </h2>
                <p className="mt-1 text-sm text-gray-600">
                  Bind the token to an active user and their permitted buyer seats.
                </p>
              </div>
              <button
                type="button"
                onClick={resetMintForm}
                disabled={isMinting}
                aria-label="Close mint token dialog"
                className="p-2 text-gray-400 hover:text-gray-600 rounded-lg hover:bg-gray-100 disabled:opacity-50"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleMint} className="flex min-h-0 flex-1 flex-col">
              <div className="overflow-y-auto px-6 py-5 space-y-5">
                {mintError && (
                  <div className="p-3 bg-red-50 border border-red-200 rounded-lg flex items-start gap-2">
                    <AlertCircle className="h-5 w-5 text-red-600 shrink-0 mt-0.5" />
                    <p className="text-sm text-red-700">{mintError}</p>
                  </div>
                )}

                <div>
                  <label htmlFor="agent-token-name" className="block text-sm font-medium text-gray-700 mb-1">
                    Name
                  </label>
                  <input
                    id="agent-token-name"
                    type="text"
                    value={name}
                    onChange={(event) => {
                      setName(event.target.value);
                      setFormErrors((current) => ({ ...current, name: undefined }));
                    }}
                    minLength={3}
                    maxLength={120}
                    required
                    aria-invalid={Boolean(formErrors.name)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary-500 focus:border-transparent"
                    placeholder="Daily reporting agent"
                  />
                  <div className="mt-1 flex justify-between gap-3 text-xs">
                    <span className={formErrors.name ? "text-red-600" : "text-gray-500"}>
                      {formErrors.name || "A recognizable name, 3–120 characters."}
                    </span>
                    <span className="text-gray-400">{name.length}/120</span>
                  </div>
                </div>

                <div>
                  <label htmlFor="agent-token-user" className="block text-sm font-medium text-gray-700 mb-1">
                    Target user
                  </label>
                  <select
                    id="agent-token-user"
                    value={targetUserId}
                    onChange={(event) => handleTargetUserChange(event.target.value)}
                    disabled={usersLoading || usersFailed}
                    required
                    aria-invalid={Boolean(formErrors.userId)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary-500 focus:border-transparent disabled:bg-gray-100"
                  >
                    <option value="">{usersLoading ? "Loading users..." : "Select a user"}</option>
                    {nonSudoUsers.length > 0 && (
                      <optgroup label="Non-sudo users">
                        {nonSudoUsers.map((user) => (
                          <UserOption key={user.id} user={user} />
                        ))}
                      </optgroup>
                    )}
                    {sudoUsers.length > 0 && (
                      <optgroup label="Sudo users (explicit buyers only)">
                        {sudoUsers.map((user) => (
                          <UserOption key={user.id} user={user} />
                        ))}
                      </optgroup>
                    )}
                  </select>
                  {usersFailed ? (
                    <p className="mt-1 text-xs text-red-600">
                      {usersError instanceof Error ? usersError.message : "Unable to load users."}
                    </p>
                  ) : (
                    <p className={cn("mt-1 text-xs", formErrors.userId ? "text-red-600" : "text-gray-500")}>
                      {formErrors.userId || "Active non-sudo users are recommended for least privilege."}
                    </p>
                  )}
                </div>

                <fieldset disabled={!selectedUser || seatsFailed || seatPermissionsFailed}>
                  <legend className="block text-sm font-medium text-gray-700 mb-2">Buyer scope</legend>
                  <label
                    className={cn(
                      "flex items-start gap-3 rounded-lg border p-3",
                      selectedUser?.role === "sudo" || isImportScope
                        ? "border-gray-200 bg-gray-50 text-gray-400"
                        : "border-gray-300 cursor-pointer hover:bg-gray-50"
                    )}
                  >
                    <input
                      type="checkbox"
                      checked={allGrantedBuyers}
                      disabled={
                        !selectedUser ||
                        selectedUser.role === "sudo" ||
                        isImportScope ||
                        availableBuyerIds.length === 0
                      }
                      onChange={(event) => {
                        setAllGrantedBuyers(event.target.checked);
                        if (event.target.checked) {
                          setSelectedBuyerIds([]);
                        }
                        setFormErrors((current) => ({ ...current, buyerScope: undefined }));
                      }}
                      className="mt-0.5 h-4 w-4 rounded-sm border-gray-300 text-primary-600 focus:ring-primary-500"
                    />
                    <span>
                      <span className="block text-sm font-medium">All granted buyers</span>
                      <span className="block text-xs mt-0.5">
                        {isImportScope
                          ? "Not available for CSV import tokens. Pick one buyer below."
                          : "The user's current seat grants bound every request. Not available to sudo users."}
                      </span>
                    </span>
                  </label>

                  <div className="relative my-3 text-center text-xs text-gray-400 before:absolute before:left-0 before:right-0 before:top-1/2 before:border-t before:border-gray-200">
                    <span className="relative bg-white px-2">
                      {isImportScope ? "or choose one buyer" : "or choose specific buyers"}
                    </span>
                  </div>

                  <div
                    role="group"
                    aria-label={t.admin.agentTokenSelectedBuyers}
                    className="rounded-lg border border-gray-300"
                  >
                    <div className="flex items-center justify-between gap-3 border-b border-gray-200 px-3 py-2">
                      <span className="text-sm font-medium text-gray-700">
                        {t.admin.agentTokenSelectedBuyers}
                      </span>
                      <span className="text-xs text-gray-500">
                        {isImportScope
                          ? selectedBuyerIds.length === 1
                            ? "1 selected"
                            : "Select 1 buyer"
                          : t.admin.agentTokenSelectedBuyersCount.replace(
                              "{count}",
                              String(selectedBuyerIds.length)
                            )}
                      </span>
                    </div>
                    <div className="max-h-44 overflow-y-auto px-3 py-2 space-y-1">
                      {availableBuyerIds.length === 0 ? (
                        <p className="text-xs text-gray-500">
                          {seatsLoading || seatPermissionsLoading ? "Loading buyer grants..." : "No buyers available."}
                        </p>
                      ) : (
                        availableBuyerIds.map((optionBuyerId) => (
                          <label key={optionBuyerId} className="flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                            <input
                              type={isImportScope ? "radio" : "checkbox"}
                              name={isImportScope ? "agent-token-import-buyer" : undefined}
                              checked={selectedBuyerIds.includes(optionBuyerId)}
                              disabled={
                                !isImportScope &&
                                !selectedBuyerIds.includes(optionBuyerId) &&
                                selectedBuyerIds.length >= MAX_AGENT_TOKEN_BUYER_IDS
                              }
                              onChange={(event) =>
                                handleSelectedBuyerChange(optionBuyerId, event.target.checked)
                              }
                              className={cn(
                                "h-4 w-4 border-gray-300 text-primary-600 focus:ring-primary-500",
                                !isImportScope && "rounded-sm"
                              )}
                            />
                            <span>{getBuyerLabel(optionBuyerId)}</span>
                          </label>
                        ))
                      )}
                    </div>
                    <p className="border-t border-gray-200 px-3 py-2 text-xs text-gray-500">
                      {isImportScope
                        ? "CSV import requires exactly one buyer administered by this user."
                        : t.admin.agentTokenSelectedBuyersHint.replace(
                            "{max}",
                            String(MAX_AGENT_TOKEN_BUYER_IDS)
                          )}
                    </p>
                  </div>
                  {seatsFailed || seatPermissionsFailed ? (
                    <p className="mt-1 text-xs text-red-600">
                      {seatPermissionsError instanceof Error
                        ? seatPermissionsError.message
                        : seatsError instanceof Error
                          ? seatsError.message
                          : "Unable to load buyer grants."}
                    </p>
                  ) : (
                    <p className={cn("mt-1 text-xs", formErrors.buyerScope ? "text-red-600" : "text-gray-500")}>
                      {formErrors.buyerScope || (
                        selectedUser?.role === "sudo"
                          ? "Select one or more buyers for this sudo user."
                          : "Buyer options come from this user's seat grants."
                      )}
                    </p>
                  )}
                </fieldset>

                <fieldset>
                  <legend className="block text-sm font-medium text-gray-700 mb-2">Scopes</legend>
                  <p className="mb-3 text-xs text-gray-500" role="status">
                    {isImportScope
                      ? "Upload-only token. Cannot connect to MCP or include read permissions."
                      : "Choose MCP read permissions, or switch to a separate CSV import token below."}
                  </p>

                  <div
                    className={cn(
                      "rounded-lg border p-3.5 transition-colors",
                      !isImportScope
                        ? "border-primary-300 bg-white ring-1 ring-primary-200/60"
                        : "border-gray-200 bg-gray-50/70"
                    )}
                  >
                    <label className="flex items-start gap-2.5 cursor-pointer">
                      <input
                        type="radio"
                        name="agent-token-scope-mode"
                        checked={!isImportScope}
                        onChange={() => handleScopeModeChange("read")}
                        className="mt-0.5 h-4 w-4 border-gray-300 text-primary-600 focus:ring-primary-500"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center justify-between gap-2">
                          <span className="text-sm font-medium text-gray-900">
                            MCP read permissions
                          </span>
                          <span className="text-xs text-gray-500">
                            {isImportScope ? "Cleared" : `${scopes.length} selected`}
                          </span>
                        </span>
                        <span className="block text-xs text-gray-500 mt-0.5">
                          Select one or more read scopes for MCP clients.
                        </span>
                      </span>
                    </label>

                    <div
                      className={cn(
                        "mt-3 grid gap-2 sm:grid-cols-2 transition-opacity",
                        isImportScope && "opacity-55"
                      )}
                    >
                      {READ_SCOPES.map((scope) => (
                        <label
                          key={scope}
                          className={cn(
                            "flex items-start gap-3 rounded-lg border p-3 cursor-pointer transition-colors",
                            scopes.includes(scope)
                              ? "border-primary-200 bg-primary-50/30"
                              : "border-gray-200 bg-white hover:bg-gray-50"
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={scopes.includes(scope)}
                            onChange={(event) => handleScopeChange(scope, event.target.checked)}
                            className="mt-0.5 h-4 w-4 rounded-sm border-gray-300 text-primary-600 focus:ring-primary-500"
                          />
                          <span className="min-w-0">
                            <span className="block text-xs font-mono text-gray-900 break-all">{scope}</span>
                            <span className="block text-xs text-gray-500 mt-1">{SCOPE_LABELS[scope]}</span>
                          </span>
                        </label>
                      ))}
                    </div>
                  </div>

                  <div className="relative my-3 text-center text-xs text-gray-400 before:absolute before:left-0 before:right-0 before:top-1/2 before:border-t before:border-gray-200">
                    <span className="relative bg-white px-2">or separate upload-only token</span>
                  </div>

                  <label
                    className={cn(
                      "flex items-start gap-3 rounded-lg border p-3.5 cursor-pointer transition-colors",
                      isImportScope
                        ? "border-amber-400 bg-amber-50/50 ring-1 ring-amber-300/60"
                        : "border-gray-200 bg-white hover:bg-gray-50"
                    )}
                  >
                    <input
                      type="radio"
                      name="agent-token-scope-mode"
                      checked={isImportScope}
                      onChange={() => handleScopeModeChange("import")}
                      className="mt-0.5 h-4 w-4 border-gray-300 text-amber-600 focus:ring-amber-500"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-mono font-medium text-gray-900 break-all">
                          {IMPORT_SCOPE}
                        </span>
                        <span className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                          Exclusive · Not for MCP
                        </span>
                      </span>
                      <span className="block text-xs text-gray-600 mt-1">
                        {SCOPE_LABELS[IMPORT_SCOPE]}
                      </span>
                      <span className="block text-xs text-gray-500 mt-1">
                        Selecting this clears all MCP read permissions above.
                      </span>
                    </span>
                  </label>

                  {formErrors.scopes && <p className="mt-1 text-xs text-red-600">{formErrors.scopes}</p>}
                </fieldset>

                <div>
                  <label htmlFor="agent-token-expiry" className="block text-sm font-medium text-gray-700 mb-1">
                    Expiry in days
                  </label>
                  <input
                    id="agent-token-expiry"
                    type="number"
                    min={1}
                    max={366}
                    step={1}
                    value={expiresInDays}
                    onChange={(event) => {
                      setExpiresInDays(event.target.value);
                      setFormErrors((current) => ({ ...current, expiresInDays: undefined }));
                    }}
                    required
                    aria-invalid={Boolean(formErrors.expiresInDays)}
                    className="w-full px-3 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-primary-500 focus:border-transparent"
                  />
                  <p className={cn("mt-1 text-xs", formErrors.expiresInDays ? "text-red-600" : "text-gray-500")}>
                    {formErrors.expiresInDays || "1–366 days. Default: 90."}
                  </p>
                </div>
              </div>

              <div className="flex justify-end gap-3 px-6 py-4 border-t border-gray-200">
                <button
                  type="button"
                  onClick={resetMintForm}
                  disabled={isMinting}
                  className="px-4 py-2 border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50 disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isMinting || usersFailed || seatsFailed || seatPermissionsFailed}
                  className="inline-flex items-center px-4 py-2 bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <KeyRound className="h-4 w-4 mr-2" />
                  {isMinting ? "Minting..." : "Mint token"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {revealedToken && (
        <div className="fixed inset-0 z-60 flex items-center justify-center bg-black/60 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="token-reveal-title"
            className="bg-white rounded-xl shadow-xl max-w-3xl w-full max-h-[90vh] overflow-y-auto p-6"
          >
            <div className="flex items-start gap-3 p-4 bg-amber-50 border border-amber-200 rounded-lg">
              <AlertTriangle className="h-6 w-6 text-amber-600 shrink-0" />
              <div>
                <h2 id="token-reveal-title" className="text-xl font-semibold text-amber-900">
                  Store this token now
                </h2>
                <p className="mt-1 text-sm text-amber-800">
                  This plaintext token is shown exactly once and cannot be retrieved again.
                </p>
              </div>
            </div>

            <div className="mt-5">
              <div className="flex items-center justify-between gap-3 mb-2">
                <h3 className="text-sm font-medium text-gray-900">Bearer token</h3>
                <button
                  type="button"
                  onClick={() => copyToClipboard(revealedToken, "token")}
                  className="inline-flex items-center px-3 py-1.5 text-sm border border-gray-300 rounded-lg hover:bg-gray-50"
                >
                  {copiedValue === "token" ? <Check className="h-4 w-4 mr-2 text-green-600" /> : <Copy className="h-4 w-4 mr-2" />}
                  {copiedValue === "token" ? "Copied" : "Copy token"}
                </button>
              </div>
              <pre className="p-4 bg-gray-950 text-green-300 rounded-lg text-sm whitespace-pre-wrap break-all select-all">
                {revealedToken}
              </pre>
            </div>

            {importOnly ? (
              <p className="mt-5 text-sm">Save as RTBCAT_IMPORT_TOKEN in the uploader’s secret store. Keep it out of MCP clients.</p>
            ) : (
              <div className="mt-5">
                <div className="flex items-center justify-between gap-3 mb-2">
                  <div>
                    <h3 className="text-sm font-medium text-gray-900">MCP client configuration</h3>
                    <p className="text-xs text-gray-500">Save RTBCAT_AGENT_TOKEN in the client secret store. Adapt the variable syntax to your client.</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => copyToClipboard(tokenConfig, "config")}
                    className="inline-flex items-center px-3 py-1.5 text-sm border border-gray-300 rounded-lg hover:bg-gray-50"
                  >
                    {copiedValue === "config" ? <Check className="h-4 w-4 mr-2 text-green-600" /> : <Copy className="h-4 w-4 mr-2" />}
                    {copiedValue === "config" ? "Copied" : "Copy config"}
                  </button>
                </div>
                <pre className="p-4 bg-gray-950 text-gray-100 rounded-lg text-sm overflow-x-auto select-all">
                  {tokenConfig}
                </pre>
              </div>
            )}

            {copyError && <p className="mt-3 text-sm text-red-600">{copyError}</p>}

            <div className="mt-6 flex justify-end">
              <button
                type="button"
                onClick={() => {
                  setRevealedToken(null);
                  setCopiedValue(null);
                  setCopyError(null);
                }}
                className="px-4 py-2 bg-primary-600 text-white rounded-lg hover:bg-primary-700"
              >
                I have stored the token
              </button>
            </div>
          </div>
        </div>
      )}

      {revokeTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="revoke-token-title"
            className="bg-white rounded-xl shadow-xl max-w-md w-full p-6"
          >
            <div className="flex items-start gap-3">
              <div className="rounded-full bg-red-100 p-2">
                <ShieldAlert className="h-6 w-6 text-red-600" />
              </div>
              <div>
                <h2 id="revoke-token-title" className="text-lg font-semibold text-gray-900">
                  Revoke agent token?
                </h2>
                <p className="mt-2 text-sm text-gray-600">
                  <span className="font-medium text-gray-900">{revokeTarget.name}</span> will stop
                  working on its next use. This action cannot be undone.
                </p>
              </div>
            </div>

            {revokeMutation.isError && (
              <div className="mt-4 p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-700">
                {revokeMutation.error instanceof Error
                  ? revokeMutation.error.message
                  : "Failed to revoke agent token."}
              </div>
            )}

            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                disabled={revokeMutation.isPending}
                onClick={() => {
                  revokeMutation.reset();
                  setRevokeTarget(null);
                }}
                className="px-4 py-2 border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={revokeMutation.isPending}
                onClick={() => revokeMutation.mutate(revokeTarget.id)}
                className="px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 disabled:opacity-50"
              >
                {revokeMutation.isPending ? "Revoking..." : "Revoke token"}
              </button>
            </div>
          </div>
        </div>
      )}

      {deleteTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-token-title"
            className="bg-white rounded-xl shadow-xl max-w-md w-full p-6"
          >
            <div className="flex items-start gap-3">
              <div className="rounded-full bg-red-100 p-2">
                <Trash2 className="h-6 w-6 text-red-600" />
              </div>
              <div>
                <h2 id="delete-token-title" className="text-lg font-semibold text-gray-900">
                  Delete agent token?
                </h2>
                <p className="mt-2 text-sm text-gray-600">
                  Permanently delete <span className="font-medium text-gray-900">{deleteTarget.name}</span>?
                  If it is still active, it will stop working immediately and be removed from this list.
                  This action cannot be undone.
                </p>
              </div>
            </div>

            {deleteMutation.isError && (
              <div className="mt-4 p-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-700">
                {deleteMutation.error instanceof Error
                  ? deleteMutation.error.message
                  : "Failed to delete agent token."}
              </div>
            )}

            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => {
                  deleteMutation.reset();
                  setDeleteTarget(null);
                }}
                className="px-4 py-2 border border-gray-300 rounded-lg text-gray-700 hover:bg-gray-50 disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => deleteMutation.mutate(deleteTarget.id)}
                className="px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 disabled:opacity-50"
              >
                {deleteMutation.isPending ? "Deleting..." : "Delete token"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function UserOption({ user }: { user: AdminUser }) {
  return <option value={user.id}>{`${user.email} — ${user.role}`}</option>;
}

export default withAdminAuth(AgentTokensPage);
