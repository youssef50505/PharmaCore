import React from 'react';
import ReactDOM from 'react-dom/client';
import App from '@/app/App';
import { ErrorBoundary } from '@/app/ErrorBoundary';
import { startClientMonitoring } from '@/shared/lib/monitoring';
import '@/index.css';

// Opt-in on the server side: with error reporting off the engine answers 204 and nothing leaves the PC.
startClientMonitoring();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);
