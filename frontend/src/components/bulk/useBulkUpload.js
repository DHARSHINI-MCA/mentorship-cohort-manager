import { useCallback, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import api from '../../api/client';

export const BULK_MAX_FILE_BYTES = 2 * 1024 * 1024; // 2 MB

function extractFilename(contentDisposition, fallback) {
  if (!contentDisposition) return fallback;
  const match = /filename="?([^";]+)"?/i.exec(contentDisposition);
  return match?.[1] || fallback;
}

export async function extractApiErrorMessage(error, fallback) {
  const data = error?.response?.data;
  if (data instanceof Blob) {
    try {
      const text = await data.text();
      const parsed = JSON.parse(text);
      if (typeof parsed?.detail === 'string') return parsed.detail;
    } catch {
      return fallback;
    }
  }
  if (typeof data?.detail === 'string') return data.detail;
  return error?.message || fallback;
}

export async function downloadBulkFile(url, fallbackFilename) {
  const response = await api.get(url, { responseType: 'blob' });
  const filename = extractFilename(response.headers?.['content-disposition'], fallbackFilename);
  const blobUrl = window.URL.createObjectURL(response.data);
  const link = document.createElement('a');
  link.href = blobUrl;
  link.setAttribute('download', filename);
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(blobUrl);
  return filename;
}

export function getBulkEndpointBase(kind) {
  return kind === 'mentor' ? '/nominations/bulk/mentors' : '/nominations/bulk/trainees';
}

/**
 * Reusable state + React Query mutations for bulk nominee uploads.
 * Works for both trainees and mentors, and is role-agnostic so any
 * authorized page (admin now, nominator later) can reuse it unchanged.
 */
export function useBulkUpload({ kind, onImported, showToast }) {
  const endpointBase = getBulkEndpointBase(kind);
  const pluralLabel = kind === 'mentor' ? 'mentors' : 'trainees';

  const [step, setStep] = useState(1); // 1: template, 2: upload, 3: validating, 4: preview, 5: confirm, 6: success
  const [selectedFile, setSelectedFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [confirmResult, setConfirmResult] = useState(null);
  const [errorMessage, setErrorMessage] = useState('');
  const [statusFilter, setStatusFilter] = useState('all'); // 'all' | 'valid' | 'invalid'

  const reset = useCallback(() => {
    setStep(1);
    setSelectedFile(null);
    setPreview(null);
    setConfirmResult(null);
    setErrorMessage('');
    setStatusFilter('all');
  }, []);

  const downloadTemplateMutation = useMutation({
    mutationFn: () =>
      downloadBulkFile(`${endpointBase}/template`, `${pluralLabel}_bulk_upload_template.xlsx`),
    onSuccess: () => {
      showToast?.('Template downloaded');
    },
    onError: async (err) => {
      const msg = await extractApiErrorMessage(err, 'Failed to download template');
      setErrorMessage(msg);
      showToast?.(msg, 'error');
    },
  });

  const downloadErrorReportMutation = useMutation({
    mutationFn: (uploadId) =>
      downloadBulkFile(
        `${endpointBase}/uploads/${uploadId}/error-report`,
        `${pluralLabel}_error_report.xlsx`
      ),
    onSuccess: () => {
      showToast?.('Error report downloaded');
    },
    onError: async (err) => {
      const msg = await extractApiErrorMessage(err, 'Failed to download error report');
      setErrorMessage(msg);
      showToast?.(msg, 'error');
    },
  });

  const previewMutation = useMutation({
    mutationFn: async (file) => {
      const formData = new FormData();
      formData.append('file', file);
      const res = await api.post(`${endpointBase}/preview`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      return res.data;
    },
    onMutate: (file) => {
      setSelectedFile(file);
      setErrorMessage('');
      setStep(3);
    },
    onSuccess: (data) => {
      setPreview(data);
      setStatusFilter('all');
      setStep(4);
    },
    onError: async (err) => {
      const msg = await extractApiErrorMessage(err, 'Failed to validate the uploaded file');
      setErrorMessage(msg);
      setStep(2);
      showToast?.(msg, 'error');
    },
  });

  const confirmMutation = useMutation({
    mutationFn: async (uploadId) => {
      const res = await api.post(`${endpointBase}/confirm`, { uploadId });
      return res.data;
    },
    onMutate: () => {
      setErrorMessage('');
    },
    onSuccess: (data) => {
      setConfirmResult(data);
      setStep(6);
      showToast?.(
        `Imported ${data.imported} ${data.imported === 1 ? kind : pluralLabel}`
      );
      onImported?.(data);
    },
    onError: async (err) => {
      const code = err?.response?.data?.code;
      const refreshedPreview = err?.response?.data?.preview;
      const msg = await extractApiErrorMessage(err, 'Failed to confirm bulk import');
      setErrorMessage(msg);
      showToast?.(msg, 'error');
      if (code === 'BULK_REVALIDATION_FAILED' && refreshedPreview) {
        setPreview(refreshedPreview);
        setStatusFilter('invalid');
        setStep(4);
      }
    },
  });

  const startUploadValidation = useCallback(
    (file) => {
      if (!file) return;
      const fileName = (file.name || '').toLowerCase();
      if (!fileName.endsWith('.xlsx')) {
        const msg = 'Please select an .xlsx Excel file.';
        setErrorMessage(msg);
        showToast?.(msg, 'error');
        return;
      }
      if (file.size === 0) {
        const msg = 'The selected file is empty.';
        setErrorMessage(msg);
        showToast?.(msg, 'error');
        return;
      }
      if (file.size > BULK_MAX_FILE_BYTES) {
        const msg = 'File exceeds the 2 MB maximum size limit.';
        setErrorMessage(msg);
        showToast?.(msg, 'error');
        return;
      }
      previewMutation.mutate(file);
    },
    [previewMutation, showToast]
  );

  return {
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
  };
}
