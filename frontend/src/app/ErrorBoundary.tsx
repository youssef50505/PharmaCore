import React from 'react';
import { AlertTriangle, RotateCw } from 'lucide-react';
import { reportError } from '@/shared/lib/monitoring';

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

/**
 * Global React Error Boundary catching unexpected render/lifecycle errors
 * and presenting a bilingual Light/Dark recovery screen.
 */
export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('PharmaCore ErrorBoundary caught error:', error, info);
    reportError(error);
  }

  handleReload = () => {
    window.location.reload();
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const isAr = typeof window !== 'undefined' && localStorage.getItem('pharmacore_lang') !== 'en';

    return (
      <div
        role="alert"
        dir={isAr ? 'rtl' : 'ltr'}
        className="min-h-screen bg-slate-50 text-slate-900 flex items-center justify-center p-6"
      >
        <div className="w-full max-w-md bg-white rounded-3xl border border-slate-200 shadow-xl p-8 text-center space-y-4">
          <div className="w-14 h-14 mx-auto rounded-2xl bg-rose-50 border border-rose-200 flex items-center justify-center">
            <AlertTriangle className="w-7 h-7 text-rose-600" />
          </div>
          <div className="space-y-1.5">
            <h1 className="text-xl font-bold text-slate-900">
              {isAr ? 'حدث خطأ غير متوقع في الشاشة' : 'Something went wrong'}
            </h1>
            <p className="text-sm text-slate-600">
              {isAr
                ? 'نأسف لهذا العطل المؤقت. يمكنك إعادة تحميل التطبيق للمتابعة بأمان.'
                : 'An unexpected interface error occurred. Reload the application to recover safely.'}
            </p>
            <p className="text-xs text-slate-500">
              {isAr ? 'Unexpected error — Reload App' : 'حدث خطأ غير متوقع — إعادة تحميل الشاشة'}
            </p>
          </div>
          {this.state.error?.message && (
            <div className="p-3 rounded-xl bg-slate-100 border border-slate-200 text-xs font-mono text-slate-700 break-words text-start" dir="ltr">
              {this.state.error.message}
            </div>
          )}
          <button
            type="button"
            onClick={this.handleReload}
            className="w-full inline-flex items-center justify-center gap-2 px-5 py-3 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-sm font-bold transition cursor-pointer"
          >
            <RotateCw className="w-4 h-4" />
            <span>{isAr ? 'إعادة تحميل الشاشة' : 'Reload App'}</span>
          </button>
        </div>
      </div>
    );
  }
}
