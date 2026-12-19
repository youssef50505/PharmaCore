import React from 'react';
import ReactDOM from 'react-dom/client';
import App from '@/app/App';
import { ErrorBoundary } from '@/app/ErrorBoundary';
import { startClientMonitoring } from '@/shared/lib/monitoring';
import { initZoom, installZoomShortcuts } from '@/shared/lib/zoom';
import { installLocalizedValidity } from '@/shared/lib/arabicValidity';
import '@/index.css';

// Opt-in on the server side: with error reporting off the engine answers 204 and nothing leaves the PC.
startClientMonitoring();

// The browser's own "Please fill out this field." bubbles speak the product's language now.
installLocalizedValidity();

// The zoom this machine was left at, before the first paint, so the cashier never sees the page jump (#2693).
initZoom();
installZoomShortcuts();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);
