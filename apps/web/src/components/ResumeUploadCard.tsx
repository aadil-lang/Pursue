"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";
import type { ResumeExtractionResponse } from "@pursue/contracts";
import {
  ApiClientError,
  extractResumeFile,
  getDocumentStorageCapabilities,
  uploadResumeDirectDocument,
  uploadResumeViaDocumentWorkflow,
} from "@/lib/api-client";

const MAX_FILE_SIZE_BYTES = 4_250_000; // Free-tier Vercel proxy-safe limit (< 4.5 MB w/ multipart framing)
const ACCEPTED_EXTENSIONS = [".pdf", ".docx"] as const;

type UploadState =
  | { kind: "idle" }
  | {
      kind: "processing";
      filename: string;
      stageLabel: string;
      progressPercent: number | null;
    }
  | { kind: "success"; result: ResumeExtractionResponse; documentId?: string | null }
  | {
      kind: "error";
      message: string;
      code: string;
      requestId?: string | null;
      retryable?: boolean;
    };

function hasAllowedExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export interface ResumeUploadCardProps {
  activeProfileId?: string | null;
  onExtractionComplete?: (result: ResumeExtractionResponse) => void;
  onLinkExtractionToProfile?: (result: ResumeExtractionResponse) => Promise<void>;
  isHostedMode?: boolean;
}

export function ResumeUploadCard({
  activeProfileId,
  onExtractionComplete,
  onLinkExtractionToProfile,
  isHostedMode = false,
}: ResumeUploadCardProps = {}) {
  const [state, setState] = useState<UploadState>({ kind: "idle" });
  const [isDragging, setIsDragging] = useState(false);
  const [selectedFileInfo, setSelectedFileInfo] = useState<string | null>(null);
  const [presignedSupported, setPresignedSupported] = useState<boolean | null>(null);
  const [storageConfigured, setStorageConfigured] = useState<boolean | null>(null);
  const [maxUploadBytes, setMaxUploadBytes] = useState<number>(MAX_FILE_SIZE_BYTES);
  const [linking, setLinking] = useState(false);
  const [linkFeedback, setLinkFeedback] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const lastFileRef = useRef<File | null>(null);

  useEffect(() => {
    if (!isHostedMode) {
      setPresignedSupported(false);
      setStorageConfigured(false);
      return;
    }
    let cancelled = false;
    getDocumentStorageCapabilities()
      .then((caps) => {
        if (!cancelled) {
          setStorageConfigured(caps.configured);
          setPresignedSupported(caps.presigned_supported);
          if (caps.max_upload_size_bytes > 0) {
            setMaxUploadBytes(caps.max_upload_size_bytes);
          }
        }
      })
      .catch(() => {
        if (!cancelled) {
          setStorageConfigured(false);
          setPresignedSupported(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [isHostedMode]);

  const processFile = useCallback(async (file: File) => {
    lastFileRef.current = file;
    setSelectedFileInfo(`${file.name} (${formatBytes(file.size)})`);

    if (!hasAllowedExtension(file.name)) {
      setState({
        kind: "error",
        code: "unsupported_file_type",
        message: "Unsupported file extension. Please select a PDF (.pdf) or DOCX (.docx) file.",
        retryable: false,
      });
      return;
    }

    if (file.size === 0) {
      setState({
        kind: "error",
        code: "empty_file",
        message: "The selected file is empty (0 bytes).",
        retryable: false,
      });
      return;
    }

    if (file.size > maxUploadBytes) {
      setState({
        kind: "error",
        code: "file_too_large",
        message: `File exceeds the ${formatBytes(maxUploadBytes)} maximum limit (${formatBytes(file.size)}).`,
        retryable: false,
      });
      return;
    }

    setState({
      kind: "processing",
      filename: file.name,
      stageLabel: isHostedMode
        ? "Preparing private storage upload..."
        : "Validating file signature and extracting text locally...",
      progressPercent: null,
    });
    setLinkFeedback(null);

    try {
      let usePresigned = isHostedMode && presignedSupported === true;
      let useDirectDocument = isHostedMode && storageConfigured === true && !usePresigned;
      if (isHostedMode && (presignedSupported === null || storageConfigured === null)) {
        try {
          const caps = await getDocumentStorageCapabilities();
          usePresigned = caps.presigned_supported;
          useDirectDocument = caps.configured && !caps.presigned_supported;
          setStorageConfigured(caps.configured);
          setPresignedSupported(caps.presigned_supported);
          if (caps.max_upload_size_bytes > 0) {
            setMaxUploadBytes(caps.max_upload_size_bytes);
          }
        } catch {
          usePresigned = false;
          useDirectDocument = false;
        }
      }

      if (usePresigned || useDirectDocument) {
        const uploader = usePresigned
          ? uploadResumeViaDocumentWorkflow
          : uploadResumeDirectDocument;
        const completed = await uploader(file, {
          profileId: activeProfileId ?? null,
          onStageChange: (stage) => {
            setState((prev) =>
              prev.kind !== "processing"
                ? prev
                : {
                    ...prev,
                    stageLabel:
                      stage === "requesting_url"
                        ? "Requesting short-lived private upload URL..."
                        : stage === "uploading"
                          ? "Uploading to encrypted private storage..."
                          : "Verifying, extracting text, and archiving encrypted blob...",
                  },
            );
          },
          onProgress: (pct) => {
            setState((prev) =>
              prev.kind !== "processing" ? prev : { ...prev, progressPercent: pct },
            );
          },
        });
        if (!completed.extraction) {
          throw new ApiClientError(
            "Uploaded document succeeded but returned no resume extraction payload.",
            { status: 500, code: "missing_extraction" },
          );
        }
        setState({
          kind: "success",
          result: completed.extraction,
          documentId: completed.document.document_id,
        });
        onExtractionComplete?.(completed.extraction);
        return;
      }

      const result = await extractResumeFile(file);
      setState({ kind: "success", result });
      onExtractionComplete?.(result);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setState({
          kind: "error",
          code: err.code,
          message: err.message,
          requestId: err.requestId,
          retryable: true,
        });
        return;
      }
      setState({
        kind: "error",
        code: "upload_failed",
        message: isHostedMode
          ? "Failed to communicate with private storage or the PURSUE backend during resume ingestion."
          : "Failed to communicate with the local backend during resume extraction.",
        retryable: true,
      });
    }
  }, [activeProfileId, isHostedMode, maxUploadBytes, onExtractionComplete, presignedSupported, storageConfigured]);

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) {
      void processFile(file);
    }
    event.target.value = "";
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    if (!isDragging) {
      setIsDragging(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void processFile(file);
    }
  };

  const handleReset = () => {
    setState({ kind: "idle" });
    setSelectedFileInfo(null);
  };

  const badgeClass =
    state.kind === "success"
      ? state.result.status === "EXTRACTED"
        ? "badge badge--ok"
        : "badge badge--warn"
      : state.kind === "error"
        ? "badge badge--err"
        : "badge badge--neutral";

  const badgeLabel =
    state.kind === "success"
      ? state.result.status === "EXTRACTED"
        ? "Extracted Locally"
        : "OCR Required"
      : state.kind === "processing"
        ? "Processing..."
        : state.kind === "error"
          ? "Extraction Error"
          : "Ready";

  return (
    <section className="card" aria-labelledby="resume-upload-heading">
      <div className="card__header">
        <div>
          <h2 id="resume-upload-heading" className="card__title">
            {isHostedMode ? "Resume Ingestion" : "Local Resume Ingestion"}
          </h2>
          <p className="card__subtitle">
            Accepted formats: <strong>PDF (.pdf)</strong>,{" "}
            <strong>DOCX (.docx)</strong> &middot; Max size:{" "}
            <strong>{formatBytes(maxUploadBytes)}</strong> &middot;{" "}
            {isHostedMode
              ? "Parsed inside your isolated workspace session"
              : "Processed locally only"}
          </p>
        </div>
        <span className={badgeClass} role="status" aria-live="polite">
          {badgeLabel}
        </span>
      </div>

      <div
        className={`dropzone ${isDragging ? "dropzone--active" : ""}`}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
      >
        <input
          ref={inputRef}
          id="resume-file-input"
          type="file"
          accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          onChange={handleFileChange}
          className="sr-only"
          disabled={state.kind === "processing"}
        />
        <p className="dropzone__title">
          Drag and drop your resume here, or choose a file from disk
        </p>
        <p className="dropzone__hint">
          {selectedFileInfo
            ? `Selected: ${selectedFileInfo}`
            : isHostedMode
              ? "Files upload over a short-lived private link, never public, and are encrypted at rest."
              : "Your resume is never uploaded to a public cloud server in local mode."}
        </p>
        <div className="dropzone__actions">
          <button
            type="button"
            className="button"
            onClick={() => inputRef.current?.click()}
            disabled={state.kind === "processing"}
          >
            {state.kind === "processing" ? "Uploading & Extracting..." : "Select Resume File"}
          </button>
          {state.kind !== "idle" && state.kind !== "processing" && (
            <button
              type="button"
              className="button button--secondary"
              onClick={handleReset}
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {state.kind === "processing" && (
        <div className="status-note" role="status" aria-live="polite">
          <p className="muted">
            {state.stageLabel} (<code>{state.filename}</code>)
            {state.progressPercent !== null ? ` — ${state.progressPercent}%` : ""}
          </p>
          {state.progressPercent !== null && (
            <progress max={100} value={state.progressPercent} aria-label="Upload progress" />
          )}
        </div>
      )}

      {state.kind === "error" && (
        <div className="alert status-note" role="alert">
          <p className="alert__title">
            {state.code === "upload_intent_expired"
              ? "Upload Link Expired"
              : `Validation / Upload Failed (${state.code})`}
          </p>
          <p className="alert__body">{state.message}</p>
          {state.requestId && (
            <p className="alert__meta">Request ID: {state.requestId}</p>
          )}
          {state.retryable && lastFileRef.current && (
            <div className="card__actions">
              <button
                type="button"
                className="button button--secondary"
                onClick={() => {
                  if (lastFileRef.current) {
                    void processFile(lastFileRef.current);
                  }
                }}
              >
                Retry Upload with Fresh Link
              </button>
            </div>
          )}
        </div>
      )}

      {state.kind === "success" && (
        <div className="extraction-result">
          <dl className="metrics">
            <div className="metric">
              <dt>Extraction ID</dt>
              <dd>
                <code>{state.result.extraction_id}</code>
              </dd>
            </div>
            <div className="metric">
              <dt>File &amp; Type</dt>
              <dd>
                {state.result.filename} ({state.result.document_type.toUpperCase()})
              </dd>
            </div>
            <div className="metric">
              <dt>Character Count</dt>
              <dd>{state.result.character_count.toLocaleString()}</dd>
            </div>
            <div className="metric">
              <dt>Page Count</dt>
              <dd>
                {state.result.page_count !== null
                  ? state.result.page_count
                  : "Not applicable (DOCX)"}
              </dd>
            </div>
            {state.result.metadata &&
              (state.result.metadata.title ||
                state.result.metadata.author ||
                state.result.metadata.subject ||
                state.result.metadata.creator) && (
                <div className="metric">
                  <dt>Document Metadata</dt>
                  <dd>
                    {[
                      state.result.metadata.title &&
                        `Title: ${state.result.metadata.title}`,
                      state.result.metadata.author &&
                        `Author: ${state.result.metadata.author}`,
                      state.result.metadata.subject &&
                        `Subject: ${state.result.metadata.subject}`,
                      state.result.metadata.creator &&
                        `Creator: ${state.result.metadata.creator}`,
                    ]
                      .filter(Boolean)
                      .join(" | ")}
                  </dd>
                </div>
              )}
          </dl>

          {state.result.warnings.length > 0 && (
            <div className="warning-box" role="status">
              <p className="warning-box__title">Extraction Warnings</p>
              <ul className="warning-box__list">
                {state.result.warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="preview">
            <h3 className="preview__heading">Extracted Text Preview</h3>
            {state.result.status === "OCR_REQUIRED" ? (
              <p className="muted">
                No selectable text could be extracted. This PDF appears to require
                OCR, which is not currently enabled.
              </p>
            ) : state.result.extracted_text ? (
              <pre className="preview__content">{state.result.extracted_text}</pre>
            ) : (
              <p className="muted">Document contained no extractable text.</p>
            )}
          </div>

          {activeProfileId && onLinkExtractionToProfile && (
            <div className="resume-link-box">
              <p className="entry-item__meta">
                Review the extracted text above before deciding what to enter into
                your profile. Linking records a reference to this extraction in
                your evidence log without overwriting existing profile fields.
              </p>
              <button
                type="button"
                className="button button--secondary"
                disabled={linking}
                onClick={() => {
                  const currentResult = state.result;
                  setLinking(true);
                  setLinkFeedback(null);
                  void onLinkExtractionToProfile(currentResult)
                    .then(() => {
                      setLinkFeedback(
                        "Resume extraction reference linked to your profile evidence log.",
                      );
                    })
                    .catch(() => {
                      setLinkFeedback(
                        "Failed to link resume extraction reference to profile.",
                      );
                    })
                    .finally(() => setLinking(false));
                }}
              >
                {linking
                  ? "Linking..."
                  : "Link Extraction Reference to Profile"}
              </button>
              {linkFeedback && (
                <p className="muted status-note" role="status">
                  {linkFeedback}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
