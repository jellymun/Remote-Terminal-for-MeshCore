import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './index.css';
import './themes.css';
import './styles.css';
import { getSavedTheme, applyTheme, initFollowOSListener } from './utils/theme';
import { applyFontScale, getSavedFontScale } from './utils/fontScale';
import { PushSubscriptionProvider } from './contexts/PushSubscriptionContext';
import { LoginScreen } from './components/LoginScreen';

// Apply saved theme before first render
applyTheme(getSavedTheme());
// Re-apply when the OS color-scheme preference changes, if on "Follow OS".
initFollowOSListener();
applyFontScale(getSavedFontScale());

function Root() {
  const [authState, setAuthState] = useState<'loading' | 'open' | 'login' | 'authenticated'>(
    'loading'
  );

  useEffect(() => {
    fetch('./api/auth/status', { cache: 'no-store' })
      .then(async (response) => {
        if (!response.ok) throw new Error('Authentication status unavailable');
        const status = await response.json();
        setAuthState(status.enabled && !status.authenticated ? 'login' : 'open');
      })
      .catch(() => setAuthState('open'));
  }, []);

  if (authState === 'loading') {
    return null;
  }
  if (authState === 'login') {
    return <LoginScreen onAuthenticated={() => setAuthState('authenticated')} />;
  }
  return (
    <PushSubscriptionProvider>
      <App />
    </PushSubscriptionProvider>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Root />
  </StrictMode>
);

// Register service worker for Web Push (requires secure context)
if ('serviceWorker' in navigator && window.isSecureContext) {
  navigator.serviceWorker.register('./sw.js').catch((err) => {
    console.warn('Service worker registration failed:', err);
  });
}
