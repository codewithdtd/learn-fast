"use client";

import { useId, useRef, useState, type ClipboardEvent, type FormEvent } from "react";

import { getExcelImportTabs, WorkbookImportError } from "@/services/api";

type SheetImportFormProps = {
  label: string;
  createsSheet?: boolean;
  onImport: (file: File, tab?: string) => Promise<string>;
};

const DEFAULT_SHEET_NAME = "Pasted vocabulary";

export function SheetImportForm({ label, createsSheet = false, onImport }: SheetImportFormProps) {
  const formId = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const importing = useRef(false);
  const [source, setSource] = useState<"file" | "paste">("file");
  const [csvText, setCsvText] = useState("");
  const [sheetName, setSheetName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [tabs, setTabs] = useState<string[]>([]);
  const [tab, setTab] = useState("");
  const [activity, setActivity] = useState<"reading" | "importing" | null>(null);
  const [error, setError] = useState<WorkbookImportError | null>(null);
  const [notice, setNotice] = useState("");
  const busy = activity !== null;

  async function chooseFile(nextFile: File | null) {
    setFile(null);
    setTabs([]);
    setTab("");
    setError(null);
    setNotice("");
    if (!nextFile) return;

    const filename = nextFile.name.toLowerCase();
    if (filename.endsWith(".csv")) {
      setFile(nextFile);
      return;
    }
    if (!filename.endsWith(".xlsx")) {
      setError(new WorkbookImportError("Choose an Excel (.xlsx) or CSV file."));
      if (fileInput.current) fileInput.current.value = "";
      return;
    }

    setActivity("reading");
    try {
      const names = await getExcelImportTabs(nextFile);
      // A multi-tab file requires an explicit choice to avoid importing the wrong list.
      setTabs(names);
      if (names.length === 1) setTab(names[0]);
      setFile(nextFile);
    } catch (caughtError) {
      setError(importError(caughtError));
      if (fileInput.current) fileInput.current.value = "";
    } finally {
      setActivity(null);
    }
  }

  async function runImport(importFile: File, selectedTab?: string) {
    if (busy || importing.current) return;
    importing.current = true;
    setActivity("importing");
    setError(null);
    setNotice("");
    try {
      setNotice(await onImport(importFile, selectedTab));
      setFile(null);
      setTabs([]);
      setTab("");
      setCsvText("");
      if (fileInput.current) fileInput.current.value = "";
    } catch (caughtError) {
      setError(importError(caughtError));
    } finally {
      importing.current = false;
      setActivity(null);
    }
  }

  async function importCsv(text: string) {
    if (!text.trim()) return;
    const name = createsSheet ? sheetName.trim() || DEFAULT_SHEET_NAME : DEFAULT_SHEET_NAME;
    if (name.includes("/") || name.includes("\\")) {
      setError(new WorkbookImportError("Use a sheet name without slashes."));
      return;
    }
    // The import API derives a new sheet's name from the CSV filename and
    // validates the pasted rows through the same path as an uploaded file.
    await runImport(new File([text], `${name}.csv`, { type: "text/csv;charset=utf-8" }));
  }

  function pasteCsv(event: ClipboardEvent<HTMLTextAreaElement>) {
    const pasted = event.clipboardData.getData("text/plain");
    // Only a paste into an empty draft starts an import. Pasting into an
    // existing draft is an edit so users can correct CSV errors before retrying.
    if (csvText.trim() || !pasted.trim()) return;
    event.preventDefault();
    if (busy || importing.current) return;
    setCsvText(pasted);
    void importCsv(pasted);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (source === "paste") {
      void importCsv(csvText);
    } else if (file && (tabs.length === 0 || tab)) {
      void runImport(file, tab || undefined);
    }
  }

  const inputClass = "min-h-11 w-full min-w-0 rounded-lg border border-solid border-muted bg-surface p-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50";
  const describedBy = error ? `${formId}-format ${formId}-error` : `${formId}-format`;
  const canSubmit = source === "paste" ? Boolean(csvText.trim()) : Boolean(file && (tabs.length === 0 || tab));

  return (
    <details className="rounded-xl border border-solid border-outline bg-surface px-4">
      <summary className="min-h-11 cursor-pointer py-3 font-semibold hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
        {label}
      </summary>
      <form className="grid gap-3 pb-4" onSubmit={submit}>
        <div className="grid gap-1">
          <label htmlFor={`${formId}-source`} className="text-sm font-semibold">Import source</label>
          <select
            id={`${formId}-source`}
            className={inputClass}
            value={source}
            disabled={busy}
            onChange={(event) => {
              setSource(event.target.value === "paste" ? "paste" : "file");
              setFile(null);
              setTabs([]);
              setTab("");
              setError(null);
              setNotice("");
            }}
          >
            <option value="file">Upload Excel or CSV</option>
            <option value="paste">Paste CSV</option>
          </select>
        </div>
        <p id={`${formId}-format`} className="text-sm">
          {source === "paste" ? "Paste CSV into the empty box to import automatically. " : "Use Excel (.xlsx) or UTF-8 CSV. "}
          Include <strong>Phrase</strong> and <strong>Meaning</strong>.
          <strong> Example EN</strong> and <strong>Example VI</strong> are optional.
        </p>
        {source === "file" ? (
          <div className="grid gap-1">
            <label htmlFor={`${formId}-file`} className="text-sm font-semibold">Vocabulary file</label>
            <input
              ref={fileInput}
              id={`${formId}-file`}
              type="file"
              accept=".xlsx,.csv"
              className={inputClass}
              aria-describedby={describedBy}
              aria-invalid={Boolean(error)}
              disabled={busy}
              onChange={(event) => void chooseFile(event.target.files?.[0] ?? null)}
            />
          </div>
        ) : (
          <>
            {createsSheet && (
              <div className="grid gap-1">
                <label htmlFor={`${formId}-name`} className="text-sm font-semibold">New sheet name (optional)</label>
                <input
                  id={`${formId}-name`}
                  type="text"
                  placeholder={DEFAULT_SHEET_NAME}
                  maxLength={255}
                  className={inputClass}
                  value={sheetName}
                  disabled={busy}
                  onChange={(event) => {
                    setSheetName(event.target.value);
                    setError(null);
                    setNotice("");
                  }}
                />
              </div>
            )}
            <div className="grid gap-1">
              <label htmlFor={`${formId}-csv`} className="text-sm font-semibold">CSV text</label>
              <textarea
                id={`${formId}-csv`}
                rows={6}
                className={`${inputClass} resize-y font-mono text-sm`}
                placeholder={"Phrase,Meaning\nfollow up,theo dõi"}
                value={csvText}
                aria-describedby={describedBy}
                aria-invalid={Boolean(error)}
                disabled={busy}
                onPaste={pasteCsv}
                onChange={(event) => {
                  setCsvText(event.target.value);
                  setError(null);
                  setNotice("");
                }}
              />
            </div>
          </>
        )}
        {source === "file" && tabs.length > 0 && (
          <div className="grid gap-1">
            <label htmlFor={`${formId}-tab`} className="text-sm font-semibold">Excel tab</label>
            <select
              id={`${formId}-tab`}
              className={inputClass}
              value={tab}
              disabled={busy}
              onChange={(event) => {
                setTab(event.target.value);
                setError(null);
              }}
            >
              <option value="" disabled>Choose a tab</option>
              {tabs.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </div>
        )}
        <div>
          <button
            type="submit"
            className="button primary min-h-11"
            disabled={busy || !canSubmit}
          >
            {activity === "importing" ? "Importing…" : label}
          </button>
        </div>
        {(activity === "reading" || notice) && (
          <p role="status">{activity === "reading" ? "Reading Excel tabs…" : notice}</p>
        )}
        {error && (
          <div className="border-l-2 border-error pl-3 text-foreground" role="alert" id={`${formId}-error`}>
            <p>{error.message}</p>
            {error.validationErrors.length > 0 && (
              <ul className="list-disc pl-5">
                {error.validationErrors.map((issue, index) => (
                  <li key={`${issue.row_number}-${issue.column}-${index}`}>
                    {issue.sheet_name}
                    {issue.row_number && `, row ${issue.row_number}`}
                    {issue.column && `, ${issue.column}`}
                    {` — ${issue.message}`}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </form>
    </details>
  );
}

function importError(error: unknown): WorkbookImportError {
  return error instanceof WorkbookImportError
    ? error
    : new WorkbookImportError("Import failed. Please try again.");
}
