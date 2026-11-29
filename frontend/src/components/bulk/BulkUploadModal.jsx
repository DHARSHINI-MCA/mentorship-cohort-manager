import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Download,
  FileSpreadsheet,
  Loader2,
  RefreshCw,
  Upload,
} from 'lucide-react';
import { Modal } from '../Modal';
import { DataTable } from '../DataTable';
import { Badge } from '../Badge';
import { useToast } from '../../context/ToastContext';
import { useBulkUpload } from './useBulkUpload';

const STEPS = [
  { id: 1, label: 'Template' },
  { id: 2, label: 'Upload' },
  { id: 3, label: 'Validating' },
  { id: 4, label: 'Preview' },
  { id: 5, label: 'Confirm' },
  { id: 6, label: 'Done' },
];

/**
 * Reusable 6-step Bulk Upload Modal for trainees and mentors.
 * Props: { kind: 'trainee' | 'mentor', role?: 'admin' | 'nominator', isOpen, onClose, onImported }
 */
export function BulkUploadModal({ kind = 'trainee', role = 'admin', isOpen, onClose, onImported }) {
  const { showToast } = useToast();
  const fileInputRef = useRef(null);
  const [isDragging, setIsDragging] = useState(false);

  const isTrainee = kind === 'trainee';
  const isNominator = role === 'nominator';
  const singularLabel = isTrainee ? 'Trainee' : 'Mentor';
  const pluralLabel = isTrainee ? 'Trainees' : 'Mentors';

  const {
    step,
    setStep,
    selectedFile,
    preview,
    confirmResult,
    errorMessage,
    setErrorMessage,
    statusFilter,
    setStatusFilter,
    reset,
    downloadTemplateMutation,
    downloadErrorReportMutation,
    previewMutation,
    confirmMutation,
    startUploadValidation,
  } = useBulkUpload({ kind, onImported, showToast });

  useEffect(() => {
    if (!isOpen) {
      reset();
      setIsDragging(false);
    }
  }, [isOpen, reset]);

  const isBusy = previewMutation.isPending || confirmMutation.isPending;

  const handleClose = () => {
    if (isBusy) return;
    onClose();
  };

  const handleFileChange = (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) startUploadValidation(file);
  };

  const handleDrop = (event) => {
    event.preventDefault();
    setIsDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) startUploadValidation(file);
  };

  const filteredRows = useMemo(() => {
    const rows = preview?.rows || [];
    if (statusFilter === 'valid') return rows.filter((r) => r.status === 'valid');
    if (statusFilter === 'invalid') return rows.filter((r) => r.status === 'invalid');
    return rows;
  }, [preview, statusFilter]);

  const columns = useMemo(
    () => [
      {
        key: 'rowNumber',
        header: 'Row #',
        className: 'w-16 font-mono text-xs text-slate-500',
        render: (row) => `#${row.rowNumber}`,
      },
      {
        key: 'name',
        header: 'Name',
        render: (row) => (
          <span className="font-semibold text-slate-800">{row.name || '—'}</span>
        ),
      },
      {
        key: 'email',
        header: 'Email',
        render: (row) => <span className="text-xs text-slate-600">{row.email || '—'}</span>,
      },
      {
        key: 'employeeId',
        header: 'Employee ID',
        render: (row) => (
          <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
            {row.employeeId || '—'}
          </span>
        ),
      },
      {
        key: 'location',
        header: 'Location',
        render: (row) => <span className="text-xs text-slate-700">{row.location || '—'}</span>,
      },
      {
        key: 'timezone',
        header: 'Time Zone',
        render: (row) => <span className="text-xs text-slate-500">{row.timezone || '—'}</span>,
      },
      {
        key: 'status',
        header: 'Status',
        render: (row) => (
          <Badge variant={row.status === 'valid' ? 'active' : 'danger'} size="sm">
            {row.status === 'valid' ? 'Valid' : 'Invalid'}
          </Badge>
        ),
      },
      {
        key: 'errors',
        header: 'Errors',
        render: (row) =>
          row.errors?.length ? (
            <ul className="space-y-0.5 text-xs text-rose-700">
              {row.errors.map((err, idx) => (
                <li key={`${err.field}-${err.code}-${idx}`}>{err.message}</li>
              ))}
            </ul>
          ) : (
            <span className="text-xs text-slate-400">—</span>
          ),
      },
    ],
    []
  );

  const summary = preview?.summary || { total: 0, valid: 0, invalid: 0, blankSkipped: 0 };

  return (
    <Modal
      isOpen={isOpen}
      onClose={handleClose}
      title={`Bulk Upload ${pluralLabel}`}
      maxWidth="max-w-5xl"
    >
      <div className="space-y-5">
        {/* Stepper header */}
        <ol className="grid grid-cols-3 gap-2 sm:grid-cols-6">
          {STEPS.map((item) => {
            const isCurrent = step === item.id;
            const isCompleted = step > item.id;
            return (
              <li
                key={item.id}
                className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-semibold transition-colors ${
                  isCurrent
                    ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                    : isCompleted
                    ? 'border-emerald-200 bg-white text-emerald-700'
                    : 'border-slate-200 bg-slate-50 text-slate-400'
                }`}
              >
                <span
                  className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold ${
                    isCurrent
                      ? 'bg-emerald-600 text-white'
                      : isCompleted
                      ? 'bg-emerald-100 text-emerald-700'
                      : 'bg-slate-200 text-slate-500'
                  }`}
                >
                  {item.id}
                </span>
                <span className="truncate">{item.label}</span>
              </li>
            );
          })}
        </ol>

        {/* Inline error banner */}
        {errorMessage && (
          <div className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <span className="flex-1 font-medium">{errorMessage}</span>
          </div>
        )}

        {/* Step 1: Download template */}
        {step === 1 && (
          <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-6">
            <div className="flex items-start gap-3">
              <div className="rounded-xl bg-emerald-100 p-2.5 text-emerald-700">
                <FileSpreadsheet className="h-5 w-5" />
              </div>
              <div className="space-y-1">
                <h4 className="text-sm font-bold text-slate-800">
                  Start with the {pluralLabel} Excel template
                </h4>
                <p className="text-xs leading-relaxed text-slate-600">
                  The template includes exact column headers, Employee ID text formatting (to preserve leading zeros),
                  a Location dropdown, and an automatic Time Zone formula. Remove or replace the sample row before uploading.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              <button
                type="button"
                onClick={() => downloadTemplateMutation.mutate()}
                disabled={downloadTemplateMutation.isPending}
                className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <Download className="h-4 w-4 text-emerald-600" />
                {downloadTemplateMutation.isPending ? 'Downloading…' : `Download ${pluralLabel} Template (.xlsx)`}
              </button>

              <button
                type="button"
                onClick={() => {
                  setErrorMessage('');
                  setStep(2);
                }}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700"
              >
                Continue to Upload
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 2: Upload file */}
        {step === 2 && (
          <div className="space-y-4">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={handleDrop}
              className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-10 text-center transition-colors ${
                isDragging
                  ? 'border-emerald-500 bg-emerald-50/70'
                  : 'border-slate-300 bg-slate-50/60 hover:border-emerald-400'
              }`}
            >
              <div className="mb-3 rounded-full bg-emerald-100 p-3 text-emerald-700">
                <Upload className="h-6 w-6" />
              </div>
              <p className="text-sm font-bold text-slate-800">
                Drag and drop your {pluralLabel} workbook here
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Excel <code className="font-mono">.xlsx</code> only · Max 2 MB · Up to 500 rows
              </p>
              <input
                ref={fileInputRef}
                type="file"
                accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                onChange={handleFileChange}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="mt-4 inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700"
              >
                Choose .xlsx File
              </button>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => {
                  setErrorMessage('');
                  setStep(1);
                }}
                className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100"
              >
                <ArrowLeft className="h-4 w-4" /> Back to Template
              </button>
              <button
                type="button"
                onClick={() => downloadTemplateMutation.mutate()}
                disabled={downloadTemplateMutation.isPending}
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-700 hover:text-emerald-800"
              >
                <Download className="h-3.5 w-3.5" /> Need the template? Download .xlsx
              </button>
            </div>
          </div>
        )}

        {/* Step 3: Validating */}
        {step === 3 && (
          <div className="flex flex-col items-center justify-center rounded-xl border border-slate-200 bg-slate-50/50 py-14 text-center">
            <Loader2 className="h-8 w-8 animate-spin text-emerald-600" />
            <p className="mt-3 text-sm font-bold text-slate-800">
              Validating {selectedFile?.name || 'workbook'}…
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Checking headers, formats, locations, and duplicate records against the database.
            </p>
          </div>
        )}

        {/* Step 4: Results / Preview */}
        {step === 4 && preview && (
          <div className="space-y-4">
            {/* Summary cards */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-xl border border-slate-200 bg-white p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Total Rows</p>
                <p className="mt-1 text-2xl font-extrabold text-slate-900">{summary.total}</p>
                {summary.blankSkipped > 0 && (
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    {summary.blankSkipped} blank row{summary.blankSkipped === 1 ? '' : 's'} skipped
                  </p>
                )}
              </div>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">Valid</p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-800">{summary.valid}</p>
                <p className="mt-0.5 text-[11px] text-emerald-700">Ready to import</p>
              </div>
              <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">Invalid</p>
                <p className="mt-1 text-2xl font-extrabold text-rose-800">{summary.invalid}</p>
                <p className="mt-0.5 text-[11px] text-rose-700">Will be skipped unless fixed</p>
              </div>
            </div>

            {/* Filter & report actions */}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="inline-flex rounded-xl border border-slate-200 bg-slate-50 p-1">
                {[
                  { key: 'all', label: `All (${summary.total})` },
                  { key: 'valid', label: `Valid (${summary.valid})` },
                  { key: 'invalid', label: `Invalid (${summary.invalid})` },
                ].map((tab) => (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => setStatusFilter(tab.key)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-bold transition-colors ${
                      statusFilter === tab.key
                        ? 'bg-white text-slate-900 shadow-sm'
                        : 'text-slate-500 hover:text-slate-800'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {summary.invalid > 0 && (
                  <button
                    type="button"
                    onClick={() => downloadErrorReportMutation.mutate(preview.uploadId)}
                    disabled={downloadErrorReportMutation.isPending}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {downloadErrorReportMutation.isPending ? 'Downloading…' : 'Download error report'}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    setErrorMessage('');
                    setStep(2);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-bold text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Upload a corrected file
                </button>
              </div>
            </div>

            <DataTable
              columns={columns}
              rows={filteredRows}
              rowKey={(row) => String(row.rowNumber)}
              pageSize={10}
              emptyMessage="No rows match this filter."
            />

            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 pt-4">
              <button
                type="button"
                onClick={handleClose}
                className="rounded-xl px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setErrorMessage('');
                  setStep(5);
                }}
                disabled={summary.valid === 0}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
              >
                Continue to Confirm ({summary.valid} valid)
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 5: Confirm */}
        {step === 5 && preview && (
          <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-6">
            <h4 className="text-base font-bold text-slate-900">
              Confirm {pluralLabel} Import
            </h4>
            <p className="text-xs leading-relaxed text-slate-600">
              You are about to import{' '}
              <span className="font-bold text-emerald-700">
                {summary.valid} valid {summary.valid === 1 ? singularLabel.toLowerCase() : pluralLabel.toLowerCase()}
              </span>{' '}
              from <span className="font-semibold text-slate-800">{preview.fileName}</span>.
            </p>

            {summary.invalid > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                <span className="font-bold">{summary.invalid}</span> invalid row
                {summary.invalid === 1 ? '' : 's'} will be skipped. You can still download the error report before or after importing.
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              <button
                type="button"
                onClick={() => setStep(4)}
                disabled={confirmMutation.isPending}
                className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100 disabled:opacity-50"
              >
                <ArrowLeft className="h-4 w-4" /> Back to Preview
              </button>

              <button
                type="button"
                onClick={() => confirmMutation.mutate(preview.uploadId)}
                disabled={confirmMutation.isPending || summary.valid === 0}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
              >
                {confirmMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                {confirmMutation.isPending
                  ? 'Importing…'
                  : `Import ${summary.valid} valid record${summary.valid === 1 ? '' : 's'}`}
              </button>
            </div>
          </div>
        )}

        {/* Step 6: Success summary */}
        {step === 6 && confirmResult && (
          <div className="space-y-4 rounded-xl border border-emerald-200 bg-emerald-50/50 p-6 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
              <CheckCircle2 className="h-6 w-6" />
            </div>
            <div className="space-y-1">
              <h4 className="text-base font-bold text-slate-900">
                Bulk Import Complete
              </h4>
              <p className="text-xs text-slate-600">
                <span className="font-bold text-emerald-700">{confirmResult.imported}</span>{' '}
                {confirmResult.imported === 1 ? singularLabel.toLowerCase() : pluralLabel.toLowerCase()} imported
                {confirmResult.skipped > 0
                  ? ` · ${confirmResult.skipped} invalid row${confirmResult.skipped === 1 ? '' : 's'} skipped`
                  : ''}
                .
              </p>
            </div>

            <div className="mx-auto max-w-lg rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs leading-relaxed text-slate-600">
              {isNominator ? (
                <>
                  {confirmResult.imported}{' '}
                  {confirmResult.imported === 1 ? singularLabel.toLowerCase() : pluralLabel.toLowerCase()}{' '}
                  {confirmResult.imported === 1 ? 'was' : 'were'} nominated. Your administrator will review them and decide where they join.
                </>
              ) : isTrainee ? (
                <>
                  Imported trainees are marked <span className="font-bold text-slate-800">&ldquo;Not in a cohort&rdquo;</span>{' '}
                  and can be added to a cohort anytime using <span className="font-bold text-slate-800">&ldquo;Add to cohort&rdquo;</span>.
                </>
              ) : (
                <>
                  Imported mentors are added to the nominations pool as{' '}
                  <span className="font-bold text-slate-800">&ldquo;Unassigned&rdquo;</span> and can be assigned to cohorts via{' '}
                  <span className="font-bold text-slate-800">&ldquo;Edit cohorts&rdquo;</span>.
                </>
              )}
            </div>

            <div className="pt-2">
              <button
                type="button"
                onClick={handleClose}
                className="rounded-xl bg-emerald-600 px-6 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700"
              >
                Done
              </button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
