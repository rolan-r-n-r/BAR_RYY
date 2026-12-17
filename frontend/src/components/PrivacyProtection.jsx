import React, { useState, useEffect, useRef, useCallback } from 'react';
import { EyeOff, AlertTriangle } from 'lucide-react';

const IDLE_TIMEOUT_MS = 15 * 60 * 1000; // 15 minutes inactivity lock

function isEditableElement(target) {
  if (!target || typeof target.closest !== 'function') return false;
  return Boolean(target.closest('input, textarea, select, [contenteditable="true"]'));
}

const REASON_COPY = {
  tab: {
    title: 'Privacy Mode Active',
    message: 'Your content is protected. Return to this tab to continue.',
  },
  blur: {
    title: 'Privacy Mode Active',
    message: 'Your content is protected. Return to this window to continue.',
  },
  pointer: {
    title: 'Privacy Mode Active',
    message: 'Your content is protected. Move your cursor back inside this tab to continue.',
  },
  idle: {
    title: 'Screen Locked Due to Inactivity',
    message: 'Your session was hidden automatically due to inactivity.',
  },
};

/**
 * Mandatory, non-dismissible full-viewport screen privacy protection and
 * inspection deterrence enforced globally across every BAR Web view.
 */
export function PrivacyProvider({ children }) {
  const [privacyReason, setPrivacyReason] = useState(null);
  const [deterrenceNotice, setDeterrenceNotice] = useState(null);
  const [isExternalFileDrag, setIsExternalFileDrag] = useState(false);

  const deterrenceTimerRef = useRef(null);
  const idleTimerRef = useRef(null);
  const lastFocusedRef = useRef(null);
  const wasLockedRef = useRef(false);
  const reasonRef = useRef(privacyReason);
  reasonRef.current = privacyReason;

  // Capture & restore focused element across privacy lock transitions
  useEffect(() => {
    const isLockedNow = Boolean(privacyReason);
    if (isLockedNow && !wasLockedRef.current) {
      const active = document.activeElement;
      if (active && active !== document.body && active.tagName !== 'IFRAME') {
        lastFocusedRef.current = active;
      }
    } else if (!isLockedNow && wasLockedRef.current) {
      const toRestore = lastFocusedRef.current;
      lastFocusedRef.current = null;
      if (toRestore && typeof toRestore.focus === 'function' && document.contains(toRestore)) {
        requestAnimationFrame(() => {
          try {
            toRestore.focus({ preventScroll: true });
          } catch {
            // Ignore elements that are no longer focusable
          }
        });
      }
    }
    wasLockedRef.current = isLockedNow;
  }, [privacyReason]);

  const showDeterrenceBanner = useCallback((msg) => {
    setDeterrenceNotice(msg);
    clearTimeout(deterrenceTimerRef.current);
    deterrenceTimerRef.current = setTimeout(() => {
      setDeterrenceNotice(null);
    }, 4000);
  }, []);

  // ── 1. Mandatory Screen Privacy Listeners (Visibility, Focus, Boundary) ──
  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.hidden) {
        setPrivacyReason('tab');
      } else {
        setPrivacyReason((prev) => (prev === 'tab' || prev === 'blur' ? null : prev));
      }
    };

    const handleWindowBlur = () => {
      // Allow clicking embedded preview <iframe> while this window still holds OS focus.
      setTimeout(() => {
        if (
          document.activeElement?.tagName === 'IFRAME' &&
          !document.hidden &&
          document.hasFocus()
        ) {
          return;
        }
        setPrivacyReason((prev) => (prev === 'idle' ? prev : 'blur'));
      }, 0);
    };

    const handleWindowFocus = () => {
      if (!document.hidden) {
        setPrivacyReason((prev) => (prev === 'blur' || prev === 'tab' ? null : prev));
      }
    };

    // Fallback OS-focus guard (covers Alt+Tab while focused inside an <iframe>)
    const focusGuardInterval = setInterval(() => {
      if (reasonRef.current === 'idle') return;
      if (document.hidden) {
        if (reasonRef.current !== 'tab') setPrivacyReason('tab');
        return;
      }
      if (!document.hasFocus() && document.activeElement?.tagName !== 'SELECT') {
        if (reasonRef.current !== 'blur') setPrivacyReason('blur');
      }
    }, 250);

    const handlePageHide = () => {
      setPrivacyReason('blur');
    };

    // Mandatory window-boundary pointer exit detection (ignores internal element moves)
    const handlePointerLeaveWindow = (e) => {
      if (e.relatedTarget != null || e.toElement != null) return;
      if (document.activeElement?.tagName === 'SELECT') return;
      setPrivacyReason((prev) => (prev === 'idle' || prev === 'blur' || prev === 'tab' ? prev : 'pointer'));
    };

    const handlePointerEnterWindow = () => {
      if (!document.hidden && document.hasFocus()) {
        setPrivacyReason((prev) => (prev === 'pointer' ? null : prev));
      }
    };

    const handlePointerMoveInside = () => {
      if (reasonRef.current === 'pointer' && !document.hidden && document.hasFocus()) {
        setPrivacyReason(null);
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    window.addEventListener('blur', handleWindowBlur);
    window.addEventListener('focus', handleWindowFocus);
    window.addEventListener('pagehide', handlePageHide);
    document.addEventListener('mouseleave', handlePointerLeaveWindow);
    document.addEventListener('mouseenter', handlePointerEnterWindow);
    document.addEventListener('mousemove', handlePointerMoveInside, { passive: true });
    window.addEventListener('mouseout', handlePointerLeaveWindow);

    return () => {
      clearInterval(focusGuardInterval);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      window.removeEventListener('blur', handleWindowBlur);
      window.removeEventListener('focus', handleWindowFocus);
      window.removeEventListener('pagehide', handlePageHide);
      document.removeEventListener('mouseleave', handlePointerLeaveWindow);
      document.removeEventListener('mouseenter', handlePointerEnterWindow);
      document.removeEventListener('mousemove', handlePointerMoveInside);
      window.removeEventListener('mouseout', handlePointerLeaveWindow);
    };
  }, []);

  // ── 2. Mandatory Inactivity Lock ──────────────────────────────────────────
  useEffect(() => {
    let lastResetAt = 0;

    const resetIdleTimer = () => {
      clearTimeout(idleTimerRef.current);
      if (reasonRef.current === 'idle') return;
      idleTimerRef.current = setTimeout(() => {
        setPrivacyReason('idle');
      }, IDLE_TIMEOUT_MS);
    };

    const resetIdleThrottled = () => {
      const now = Date.now();
      if (now - lastResetAt < 1000) return;
      lastResetAt = now;
      resetIdleTimer();
    };

    const directEvents = ['pointerdown', 'keydown', 'touchstart'];
    const activityEvents = ['wheel', 'scroll'];
    directEvents.forEach((evt) => window.addEventListener(evt, resetIdleTimer, { passive: true }));
    activityEvents.forEach((evt) => window.addEventListener(evt, resetIdleThrottled, { passive: true }));
    resetIdleTimer();

    return () => {
      clearTimeout(idleTimerRef.current);
      directEvents.forEach((evt) => window.removeEventListener(evt, resetIdleTimer));
      activityEvents.forEach((evt) => window.removeEventListener(evt, resetIdleThrottled));
    };
  }, []);

  // ── 3. Mandatory Browser Inspection Deterrence ────────────────────────────
  useEffect(() => {
    const handleContextMenu = (e) => {
      if (isEditableElement(e.target)) return;
      e.preventDefault();
      showDeterrenceBanner('Context menu is disabled to protect displayed content.');
    };

    const handleKeyDown = (e) => {
      const key = (e.key || '').toUpperCase();
      const modShift = (e.ctrlKey || e.metaKey) && e.shiftKey;
      const macOptMod = e.metaKey && e.altKey;
      const isDevToolsShortcut =
        key === 'F12' ||
        ((modShift || macOptMod) && (key === 'I' || key === 'J' || key === 'C')) ||
        ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && key === 'U' && !isEditableElement(e.target));

      if (isDevToolsShortcut) {
        e.preventDefault();
        showDeterrenceBanner(
          'Browser inspection shortcuts are restricted on protected content.'
        );
      }
    };

    document.addEventListener('contextmenu', handleContextMenu);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('contextmenu', handleContextMenu);
      window.removeEventListener('keydown', handleKeyDown);
      clearTimeout(deterrenceTimerRef.current);
    };
  }, [showDeterrenceBanner]);

  const activeCopy = REASON_COPY[privacyReason] || REASON_COPY.tab;
  const isLocked = Boolean(privacyReason);

  return (
    <>
      {/* Underlying application — hidden/blurred without unmounting when locked */}
      <div
        aria-hidden={isLocked ? 'true' : undefined}
        style={
          isLocked
            ? {
                filter: 'blur(22px)',
                visibility: 'hidden',
                pointerEvents: 'none',
                userSelect: 'none',
              }
            : undefined
        }
      >
        {children}
      </div>

      {/* Non-dismissible security notice when inspection shortcut/context menu attempted */}
      {deterrenceNotice && !isLocked && (
        <div
          role="status"
          aria-live="polite"
          style={{
            position: 'fixed',
            top: 68,
            left: '1rem',
            right: '1rem',
            margin: '0 auto',
            zIndex: 250,
            maxWidth: 440,
            padding: '0.625rem 0.875rem',
            borderRadius: '0.75rem',
            background: '#2A2018',
            color: '#FAF4E6',
            border: '1px solid rgba(180,121,30,0.45)',
            boxShadow: '0 8px 28px rgba(42,32,24,0.28)',
            display: 'flex',
            alignItems: 'center',
            gap: '0.5rem',
            fontSize: '0.8125rem',
            lineHeight: 1.4,
            pointerEvents: 'none',
          }}
        >
          <AlertTriangle size={15} style={{ color: '#CE9530', flexShrink: 0 }} />
          <span style={{ flex: 1 }}>{deterrenceNotice}</span>
        </div>
      )}

      {/* Mandatory Full-Viewport Screen Privacy Overlay */}
      {isLocked && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Screen Privacy Protection"
          data-testid="privacy-protection-overlay"
          onDragEnter={(e) => {
            if (e.dataTransfer?.types?.includes?.('Files')) {
              e.preventDefault();
              setIsExternalFileDrag(true);
            }
          }}
          onDragOver={(e) => {
            if (e.dataTransfer?.types?.includes?.('Files')) {
              e.preventDefault();
              setIsExternalFileDrag(true);
            }
          }}
          onDragLeave={(e) => {
            if (e.currentTarget === e.target) {
              setIsExternalFileDrag(false);
            }
          }}
          onDrop={(e) => {
            setIsExternalFileDrag(false);
            const file = e.dataTransfer?.files?.[0];
            if (file) {
              e.preventDefault();
              window.dispatchEvent(new CustomEvent('bar:external-file-drop', { detail: file }));
            }
          }}
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 9999,
            background: 'rgba(28, 22, 16, 0.98)',
            backdropFilter: 'blur(24px)',
            WebkitBackdropFilter: 'blur(24px)',
            color: '#FAF4E6',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '1.5rem',
            textAlign: 'center',
          }}
        >
          <div
            style={{
              maxWidth: 400,
              width: '100%',
              padding: '2rem 1.5rem',
              borderRadius: '1rem',
              background: 'rgba(42, 32, 24, 0.95)',
              border: isExternalFileDrag
                ? '2px dashed rgba(206, 149, 48, 0.85)'
                : '1px solid rgba(206, 149, 48, 0.30)',
              boxShadow: '0 24px 64px rgba(0, 0, 0, 0.45)',
            }}
          >
            <div
              style={{
                width: 52,
                height: 52,
                borderRadius: '50%',
                margin: '0 auto 1rem',
                background: 'rgba(206, 149, 48, 0.14)',
                border: '1px solid rgba(206, 149, 48, 0.32)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: '#CE9530',
              }}
            >
              <EyeOff size={24} />
            </div>
            <h2 style={{ fontSize: '1.375rem', fontWeight: 700, color: '#FAF4E6', margin: '0 0 0.5rem' }}>
              {isExternalFileDrag ? 'Drop File to Load' : activeCopy.title}
            </h2>
            <p style={{ fontSize: '0.875rem', color: '#E6D9BC', lineHeight: 1.6, margin: privacyReason === 'idle' ? '0 0 1.25rem' : 0 }}>
              {isExternalFileDrag
                ? 'Release to pass this file to the active upload form while keeping your screen protected.'
                : activeCopy.message}
            </p>
            {privacyReason === 'idle' && (
              <button
                type="button"
                onClick={() => setPrivacyReason(null)}
                style={{
                  minHeight: 44,
                  padding: '0 1.25rem',
                  borderRadius: '0.625rem',
                  border: '1px solid rgba(206, 149, 48, 0.45)',
                  background: '#8F5E16',
                  color: '#FFFDF6',
                  fontSize: '0.875rem',
                  fontWeight: 600,
                  cursor: 'pointer',
                }}
              >
                Unlock Screen
              </button>
            )}
          </div>
        </div>
      )}
    </>
  );
}

export default PrivacyProvider;
