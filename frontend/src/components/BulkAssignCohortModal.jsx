import React, { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Loader2,
  Users,
} from 'lucide-react';
import api from '../api/client';
import { useToast } from '../context/ToastContext';
import { Modal } from './Modal';
import { Badge } from './Badge';

/**
 * 3-step modal for bulk-assigning selected pool trainees to one open cohort.
 * Props: { isOpen, onClose, selectedRows, onDone }
 */
export function BulkAssignCohortModal({ isOpen, onClose, selectedRows = [], onDone }) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const [step, setStep] = useState('select'); // 'select' | 'confirm' | 'result'
  const [selectedCohortId, setSelectedCohortId] = useState('');
  const [errorMessage, setErrorMessage] = useState('');
  const [resultData, setResultData] = useState(null);

  useEffect(() => {
    if (isOpen) {
      setStep('select');
      setSelectedCohortId('');
      setErrorMessage('');
      setResultData(null);
    }
  }, [isOpen]);

  const { data: cohortsData, isLoading: cohortsLoading } = useQuery({
    queryKey: ['cohorts', 'forAllocation'],
    queryFn: async () => (await api.get('/cohorts?limit=100')).data,
    enabled: isOpen,
  });

  const openCohorts = useMemo(
    () => (cohortsData?.items || []).filter((cohort) => cohort.status !== 'closed'),
    [cohortsData]
  );

  const selectedCohort = useMemo(
    () => openCohorts.find((cohort) => cohort.id === selectedCohortId) || null,
    [openCohorts, selectedCohortId]
  );

  const { eligibleTrainees, alreadyAssignedTrainees } = useMemo(() => {
    const eligible = [];
    const assigned = [];
    for (const row of selectedRows) {
      if (row.cohortId) {
        assigned.push(row);
      } else {
        eligible.push(row);
      }
    }
    return { eligibleTrainees: eligible, alreadyAssignedTrainees: assigned };
  }, [selectedRows]);

  const allocateMutation = useMutation({
    mutationFn: async ({ cohortId, ids }) =>
      (await api.post(`/cohorts/${cohortId}/trainees/allocate`, { ids })).data,
    onMutate: () => {
      setErrorMessage('');
    },
    onSuccess: (data, variables) => {
      queryClient.invalidateQueries({ queryKey: ['adminNominees'] });
      queryClient.invalidateQueries({ queryKey: ['nomineePool'] });
      queryClient.invalidateQueries({ queryKey: ['cohorts'] });
      queryClient.invalidateQueries({ queryKey: ['cohort', variables.cohortId] });
      queryClient.invalidateQueries({ queryKey: ['cohortTrainees', variables.cohortId] });
      setResultData(data);
      setStep('result');
      showToast(
        `${data.allocated} trainee${data.allocated === 1 ? '' : 's'} assigned to ${data.cohortName || selectedCohort?.name || 'cohort'}`
      );
    },
    onError: (err) => {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : 'Failed to assign trainees to cohort';
      setErrorMessage(msg);
      showToast(msg, 'error');
    },
  });

  const handleClose = () => {
    if (allocateMutation.isPending) return;
    if (step === 'result') {
      onDone?.();
    } else {
      onClose?.();
    }
  };

  const resultRows = useMemo(() => {
    if (!resultData) return [];
    const skipped = (resultData.skipped || []).map((item) => ({
      ...item,
      outcome: 'skipped',
    }));
    const failed = (resultData.failed || []).map((item) => ({
      ...item,
      outcome: 'failed',
    }));
    return [...skipped, ...failed];
  }, [resultData]);

  return (
    <Modal
      isOpen={isOpen}
      onClose={handleClose}
      title="Bulk Assign Trainees to Cohort"
      maxWidth="max-w-3xl"
    >
      <div className="space-y-5">
        {errorMessage && (
          <div className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <span className="flex-1 font-medium">{errorMessage}</span>
          </div>
        )}

        {/* Step 1: Select cohort & review selected trainees */}
        {step === 'select' && (
          <div className="space-y-5">
            {alreadyAssignedTrainees.length > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900 space-y-2">
                <div className="flex items-start gap-2 font-bold">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <span>
                    These {alreadyAssignedTrainees.length} trainee
                    {alreadyAssignedTrainees.length === 1 ? ' is' : 's are'} already in a cohort and will NOT be moved
                  </span>
                </div>
                <p className="text-amber-800">
                  They are excluded from this bulk assignment. Use &ldquo;Edit cohort&rdquo; on an individual row to move them.
                </p>
                <ul className="flex flex-wrap gap-1.5 pt-1">
                  {alreadyAssignedTrainees.map((row) => (
                    <li
                      key={row.id}
                      className="rounded-lg border border-amber-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-amber-900"
                    >
                      {row.name} ({row.cohortName || 'Assigned'})
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600">
                  Selected Trainees ({selectedRows.length})
                </h4>
                <span className="text-xs font-semibold text-emerald-700">
                  {eligibleTrainees.length} eligible
                </span>
              </div>
              <div className="max-h-48 overflow-y-auto rounded-xl border border-slate-200 divide-y divide-slate-100">
                {selectedRows.map((row) => {
                  const isSameCohort = !!selectedCohortId && row.cohortId === selectedCohortId;
                  return (
                    <div
                      key={row.id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <span className="font-semibold text-slate-800">{row.name}</span>
                        <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
                          {row.employeeId || '—'}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        {isSameCohort && (
                          <span className="text-[11px] font-semibold text-amber-700">
                            already in this cohort
                          </span>
                        )}
                        {row.cohortId ? (
                          <Badge variant="active" size="sm">
                            {row.cohortName || 'In a cohort'}
                          </Badge>
                        ) : (
                          <Badge variant="draft" size="sm">
                            Not in a cohort
                          </Badge>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-600">
                Choose Target Cohort
              </h4>
              <div className="max-h-56 overflow-y-auto rounded-xl border border-slate-200 p-2 space-y-1">
                {cohortsLoading ? (
                  <p className="p-4 text-center text-xs text-slate-500">Loading cohorts…</p>
                ) : openCohorts.length === 0 ? (
                  <p className="p-4 text-center text-xs text-slate-500">
                    No open cohorts available. Create a draft or active cohort first.
                  </p>
                ) : (
                  openCohorts.map((cohort) => {
                    const checked = selectedCohortId === cohort.id;
                    return (
                      <label
                        key={cohort.id}
                        className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2.5 transition-colors ${
                          checked ? 'bg-emerald-50/80' : 'hover:bg-slate-50'
                        }`}
                      >
                        <input
                          type="radio"
                          name="bulk-assign-cohort"
                          checked={checked}
                          onChange={() => {
                            setSelectedCohortId(cohort.id);
                            setErrorMessage('');
                          }}
                          className="h-4 w-4 accent-emerald-600"
                        />
                        <span className="text-sm font-semibold text-slate-800">{cohort.name}</span>
                        <span className="ml-auto">
                          <Badge variant={cohort.status === 'active' ? 'active' : 'draft'} size="sm">
                            {cohort.status}
                          </Badge>
                        </span>
                      </label>
                    );
                  })
                )}
              </div>
            </div>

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
                disabled={!selectedCohort || eligibleTrainees.length === 0}
                onClick={() => {
                  setErrorMessage('');
                  setStep('confirm');
                }}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
              >
                Continue
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        {/* Step 2: Confirm */}
        {step === 'confirm' && selectedCohort && (
          <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-6">
            <div className="flex items-start gap-3">
              <div className="rounded-xl bg-emerald-100 p-2.5 text-emerald-700">
                <Users className="h-5 w-5" />
              </div>
              <div className="space-y-1">
                <h4 className="text-base font-bold text-slate-900">
                  Assign {eligibleTrainees.length} trainee{eligibleTrainees.length === 1 ? '' : 's'} to {selectedCohort.name}?
                </h4>
                <p className="text-xs leading-relaxed text-slate-600">
                  <span className="font-bold text-emerald-700">{eligibleTrainees.length}</span> eligible trainee
                  {eligibleTrainees.length === 1 ? '' : 's'} will be submitted for assignment.
                  {alreadyAssignedTrainees.length > 0 && (
                    <>
                      {' '}
                      <span className="font-bold text-amber-700">{alreadyAssignedTrainees.length}</span> already-assigned trainee
                      {alreadyAssignedTrainees.length === 1 ? '' : 's'} will be skipped and left in their current cohort.
                    </>
                  )}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              <button
                type="button"
                onClick={() => {
                  setErrorMessage('');
                  setStep('select');
                }}
                disabled={allocateMutation.isPending}
                className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100 disabled:opacity-50"
              >
                <ArrowLeft className="h-4 w-4" /> Back
              </button>

              <button
                type="button"
                disabled={allocateMutation.isPending || eligibleTrainees.length === 0}
                onClick={() =>
                  allocateMutation.mutate({
                    cohortId: selectedCohort.id,
                    ids: eligibleTrainees.map((row) => row.id),
                  })
                }
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-emerald-700 disabled:opacity-50"
              >
                {allocateMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                {allocateMutation.isPending ? 'Assigning…' : 'Confirm assignment'}
              </button>
            </div>
          </div>
        )}

        {/* Step 3: Result */}
        {step === 'result' && resultData && (
          <div className="space-y-4">
            <div className="flex items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-4">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
                <CheckCircle2 className="h-5 w-5" />
              </div>
              <div>
                <h4 className="text-sm font-bold text-slate-900">
                  Bulk Assignment Complete · {resultData.cohortName || selectedCohort?.name}
                </h4>
                <p className="text-xs text-slate-600">
                  Processed {resultData.summary?.requested ?? resultData.allocated} requested trainee
                  {(resultData.summary?.requested ?? resultData.allocated) === 1 ? '' : 's'}.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-emerald-700">Assigned</p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-800">
                  {resultData.summary?.assigned ?? resultData.allocated ?? 0}
                </p>
              </div>
              <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-amber-700">Skipped</p>
                <p className="mt-1 text-2xl font-extrabold text-amber-800">
                  {resultData.summary?.skipped ?? resultData.skipped?.length ?? 0}
                </p>
              </div>
              <div className="rounded-xl border border-rose-200 bg-rose-50/70 p-4">
                <p className="text-[11px] font-bold uppercase tracking-wider text-rose-700">Failed</p>
                <p className="mt-1 text-2xl font-extrabold text-rose-800">
                  {resultData.summary?.failed ?? resultData.failed?.length ?? 0}
                </p>
              </div>
            </div>

            {resultRows.length > 0 && (
              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="px-3.5 py-2.5">Trainee</th>
                      <th className="px-3.5 py-2.5">Employee ID</th>
                      <th className="px-3.5 py-2.5">Status</th>
                      <th className="px-3.5 py-2.5">Code</th>
                      <th className="px-3.5 py-2.5">Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {resultRows.map((item, idx) => (
                      <tr key={`${item.id}-${item.code}-${idx}`}>
                        <td className="px-3.5 py-2.5 font-semibold text-slate-800">
                          {item.name || item.id}
                        </td>
                        <td className="px-3.5 py-2.5 font-mono text-slate-600">
                          {item.employeeId || '—'}
                        </td>
                        <td className="px-3.5 py-2.5">
                          <Badge variant={item.outcome === 'failed' ? 'danger' : 'draft'} size="sm">
                            {item.outcome}
                          </Badge>
                        </td>
                        <td className="px-3.5 py-2.5 font-mono text-[11px] text-slate-600">
                          {item.code || '—'}
                        </td>
                        <td className="px-3.5 py-2.5 text-slate-700">{item.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="flex justify-end border-t border-slate-100 pt-4">
              <button
                type="button"
                onClick={() => onDone?.()}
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
