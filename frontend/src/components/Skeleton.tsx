import React from 'react';

/** Pulsing placeholder block shown while a page loads. */
export const Skeleton: React.FC<{ className?: string }> = ({ className = 'h-4 w-full' }) => (
  <div aria-hidden="true" className={`animate-pulse rounded-lg bg-slate-200 ${className}`} />
);

/** A stack of card-shaped skeleton rows for list pages. */
export const SkeletonList: React.FC<{ rows?: number; label: string }> = ({ rows = 4, label }) => (
  <div role="status" aria-busy="true" aria-label={label} className="space-y-2.5">
    {Array.from({ length: rows }, (_, i) => (
      <div key={i} className="p-4 rounded-2xl border border-slate-200 bg-white flex items-start gap-3">
        <Skeleton className="h-5 w-5 rounded-full shrink-0" />
        <div className="flex-1 space-y-2">
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-3 w-2/3" />
          <Skeleton className="h-3 w-1/4" />
        </div>
      </div>
    ))}
  </div>
);
