"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { usePathname } from "next/navigation";
import type {
  CandidateProfilePatch,
  CandidateProfileResponse,
  HealthResponse,
  HostedSessionStatusResponse,
  ResumeExtractionResponse,
} from "@pursue/contracts";
import {
  ApiClientError,
  AUTH_REQUIRED_EVENT,
  clearLocalApiToken,
  createCandidateProfile,
  fetchBackendHealth,
  getCandidateProfile,
  getHostedSessionStatus,
  hasLocalApiToken,
  listCandidateProfiles,
  logoutHostedSession,
  setLocalApiToken,
  switchHostedTenant,
  updateCandidateProfile,
} from "@/lib/api-client";

export interface SaveBannerState {
  kind: "success" | "error";
  message: string;
}

interface WorkspaceContextValue {
  health: HealthResponse | null;
  isHostedMode: boolean;
  hostedSession: HostedSessionStatusResponse | null;
  profileRecord: CandidateProfileResponse | null;
  loading: boolean;
  creatingProfile: boolean;
  savingSection: string | null;
  loadError: string | null;
  authRequired: boolean;
  localTokenLoaded: boolean;
  saveFeedback: SaveBannerState | null;
  refreshToken: number;
  latestExtraction: ResumeExtractionResponse | null;
  setLatestExtraction: (res: ResumeExtractionResponse | null) => void;
  setSaveFeedback: (fb: SaveBannerState | null) => void;
  loadExistingProfile: (signal?: AbortSignal) => Promise<void>;
  refreshActiveProfile: () => Promise<void>;
  createEmptyProfile: () => Promise<void>;
  handleSavePatch: (
    sectionKey: string,
    patch: CandidateProfilePatch,
    changeReason: string,
  ) => Promise<void>;
  handleLinkExtractionToProfile: (result: ResumeExtractionResponse) => Promise<void>;
  unlockLocalSession: (token: string) => void;
  clearLocalSession: () => void;
  signOutHosted: () => Promise<void>;
  switchTenant: (tenantId: string) => Promise<void>;
  bumpRefresh: () => void;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [isHostedMode, setIsHostedMode] = useState(false);
  const [hostedSession, setHostedSession] = useState<HostedSessionStatusResponse | null>(null);
  const [profileRecord, setProfileRecord] = useState<CandidateProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [creatingProfile, setCreatingProfile] = useState(false);
  const [savingSection, setSavingSection] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [localTokenLoaded, setLocalTokenLoaded] = useState(hasLocalApiToken());
  const [saveFeedback, setSaveFeedback] = useState<SaveBannerState | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [latestExtraction, setLatestExtraction] = useState<ResumeExtractionResponse | null>(null);

  // Clear transient save banners cleanly whenever route changes.
  useEffect(() => {
    setSaveFeedback(null);
  }, [pathname]);

  const loadExistingProfile = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError(null);
    setAuthRequired(false);
    try {
      const nextHealth = await fetchBackendHealth(signal).catch(() => null);
      if (nextHealth) {
        setHealth(nextHealth);
      }
      const hosted = nextHealth?.database.backend === "postgres";
      setIsHostedMode(hosted);

      if (hosted) {
        try {
          const hs = await getHostedSessionStatus(signal);
          setHostedSession(hs);
        } catch (authErr) {
          if (authErr instanceof DOMException && authErr.name === "AbortError") return;
          if (
            authErr instanceof ApiClientError &&
            (authErr.status === 401 ||
              authErr.code === "authentication_required" ||
              authErr.code === "session_expired" ||
              authErr.code === "session_revoked")
          ) {
            setHostedSession(null);
            setAuthRequired(true);
            return;
          }
          throw authErr;
        }
      }

      const res = await listCandidateProfiles(signal);
      setProfileRecord(res.profiles[0] ?? null);
      setLocalTokenLoaded(hasLocalApiToken());
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (
        err instanceof ApiClientError &&
        (err.status === 401 ||
          err.code === "unauthorized" ||
          err.code === "session_invalidated" ||
          err.code === "authentication_required" ||
          err.code === "session_expired" ||
          err.code === "session_revoked")
      ) {
        setAuthRequired(true);
        setLocalTokenLoaded(false);
        return;
      }
      setLoadError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Unable to connect to the PURSUE backend.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadExistingProfile(controller.signal);
    return () => controller.abort();
  }, [loadExistingProfile]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleAuthRequired = () => {
      setAuthRequired(true);
      setLocalTokenLoaded(false);
    };
    window.addEventListener(AUTH_REQUIRED_EVENT, handleAuthRequired);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, handleAuthRequired);
  }, []);

  const refreshActiveProfile = useCallback(async () => {
    if (!profileRecord) return;
    const latest = await getCandidateProfile(profileRecord.profile_id);
    setProfileRecord(latest);
    setRefreshToken((n) => n + 1);
  }, [profileRecord]);

  const createEmptyProfile = useCallback(async () => {
    setCreatingProfile(true);
    setLoadError(null);
    setSaveFeedback(null);
    try {
      const created = await createCandidateProfile({
        profile: { has_resume: false },
        change_reason: "Initial candidate profile created from workspace",
        source_type: "user_provided",
      });
      setProfileRecord(created);
      setRefreshToken((n) => n + 1);
      setSaveFeedback({
        kind: "success",
        message: isHostedMode
          ? "Encrypted candidate profile created (Version 1)."
          : "Encrypted local candidate profile created (Version 1).",
      });
    } catch (err) {
      setLoadError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to create candidate profile.",
      );
    } finally {
      setCreatingProfile(false);
    }
  }, [isHostedMode]);

  const handleSavePatch = useCallback(
    async (sectionKey: string, patch: CandidateProfilePatch, changeReason: string) => {
      if (!profileRecord) return;
      setSavingSection(sectionKey);
      setSaveFeedback(null);
      try {
        const updated = await updateCandidateProfile(profileRecord.profile_id, {
          profile: patch,
          change_reason: changeReason,
          source_type: "user_provided",
        });
        setProfileRecord(updated);
        setRefreshToken((n) => n + 1);
        setSaveFeedback({
          kind: "success",
          message: `Saved changes (${changeReason}) — Version ${updated.current_version}.`,
        });
      } catch (err) {
        setSaveFeedback({
          kind: "error",
          message:
            err instanceof ApiClientError
              ? `Failed to save changes: ${err.message} (${err.code})`
              : isHostedMode
                ? "Failed to save changes to the PURSUE backend."
                : "Failed to save changes to the local backend.",
        });
        throw err;
      } finally {
        setSavingSection(null);
      }
    },
    [isHostedMode, profileRecord],
  );

  const handleLinkExtractionToProfile = useCallback(
    async (result: ResumeExtractionResponse) => {
      if (!profileRecord) return;
      const updated = await updateCandidateProfile(profileRecord.profile_id, {
        profile: { has_resume: true },
        evidence: [
          {
            attribute_path: "has_resume",
            claim: "Candidate uploaded and reviewed a resume document",
            value: result.filename,
            source_type: "resume",
            source_reference: result.extraction_id,
            supporting_excerpt: result.extracted_text
              ? result.extracted_text.slice(0, 280)
              : null,
            confidence: 0.9,
            verification_status: "unverified",
          },
        ],
        change_reason: `Linked resume extraction (${result.document_type.toUpperCase()})`,
        source_type: "resume",
      });
      setProfileRecord(updated);
      setRefreshToken((n) => n + 1);
      setSaveFeedback({
        kind: "success",
        message: `Linked resume extraction reference (${result.filename}) without overwriting existing fields — Version ${updated.current_version}.`,
      });
    },
    [profileRecord],
  );

  const unlockLocalSession = useCallback(
    (token: string) => {
      setLocalApiToken(token);
      setLocalTokenLoaded(hasLocalApiToken());
      setRefreshToken((n) => n + 1);
      void loadExistingProfile();
    },
    [loadExistingProfile],
  );

  const clearLocalSession = useCallback(() => {
    clearLocalApiToken();
    setLocalTokenLoaded(false);
  }, []);

  const signOutHosted = useCallback(async () => {
    await logoutHostedSession();
    setHostedSession(null);
    setProfileRecord(null);
    setAuthRequired(true);
  }, []);

  const switchTenant = useCallback(
    async (tenantId: string) => {
      const switched = await switchHostedTenant(tenantId);
      setHostedSession(switched);
      void loadExistingProfile();
    },
    [loadExistingProfile],
  );

  const bumpRefresh = useCallback(() => {
    setRefreshToken((n) => n + 1);
  }, []);

  return (
    <WorkspaceContext.Provider
      value={{
        health,
        isHostedMode,
        hostedSession,
        profileRecord,
        loading,
        creatingProfile,
        savingSection,
        loadError,
        authRequired,
        localTokenLoaded,
        saveFeedback,
        refreshToken,
        latestExtraction,
        setLatestExtraction,
        setSaveFeedback,
        loadExistingProfile,
        refreshActiveProfile,
        createEmptyProfile,
        handleSavePatch,
        handleLinkExtractionToProfile,
        unlockLocalSession,
        clearLocalSession,
        signOutHosted,
        switchTenant,
        bumpRefresh,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace(): WorkspaceContextValue {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error("useWorkspace must be used inside WorkspaceProvider.");
  }
  return ctx;
}
