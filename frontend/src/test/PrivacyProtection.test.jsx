import React from 'react';
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import PrivacyProvider from '../components/PrivacyProtection';

describe('PrivacyProtection (Mandatory, Non-Optional Screen Privacy)', () => {
  beforeEach(() => {
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  });

  it('activates mandatory non-dismissible overlay on tab switch and restores only upon return', () => {
    render(
      <PrivacyProvider>
        <input aria-label="Secret note" defaultValue="TopSecretValue" />
      </PrivacyProvider>
    );

    // No settings toggle or opt-out UI should be rendered
    expect(screen.queryByRole('button', { name: /Privacy and security settings/i })).toBeNull();
    expect(screen.queryByTestId('privacy-protection-overlay')).toBeNull();

    act(() => {
      Object.defineProperty(document, 'hidden', { value: true, configurable: true });
      fireEvent(document, new Event('visibilitychange'));
    });

    const overlay = screen.getByTestId('privacy-protection-overlay');
    expect(overlay).toBeInTheDocument();
    expect(overlay).toHaveTextContent(/Your content is protected\. Return to this tab to continue\./i);
    // Receiver cannot dismiss the privacy lock while tab is hidden
    expect(screen.queryByRole('button', { name: /Resume|Dismiss|Close/i })).toBeNull();

    act(() => {
      Object.defineProperty(document, 'hidden', { value: false, configurable: true });
      fireEvent(document, new Event('visibilitychange'));
    });

    expect(screen.queryByTestId('privacy-protection-overlay')).toBeNull();
    expect(screen.getByLabelText('Secret note')).toHaveValue('TopSecretValue');
  });

  it('mandatorily hides content on cursor exit outside window, ignores internal moves, and has no dismiss button', () => {
    render(
      <PrivacyProvider>
        <div data-testid="inner-child">Sensitive Data</div>
      </PrivacyProvider>
    );

    // Internal movement (relatedTarget present) must NOT trigger privacy overlay
    act(() => {
      window.dispatchEvent(
        new MouseEvent('mouseout', {
          bubbles: true,
          clientX: 120,
          clientY: 120,
          relatedTarget: screen.getByTestId('inner-child'),
        })
      );
    });
    expect(screen.queryByTestId('privacy-protection-overlay')).toBeNull();

    // Leaving document viewport (relatedTarget: null) triggers non-dismissible overlay immediately
    act(() => {
      document.dispatchEvent(
        new MouseEvent('mouseleave', { bubbles: false, clientX: 250, clientY: 3, relatedTarget: null })
      );
    });
    const overlay = screen.getByTestId('privacy-protection-overlay');
    expect(overlay).toHaveTextContent(/Move your cursor back inside this tab/i);
    expect(screen.queryByRole('button', { name: /Resume|Dismiss|Close/i })).toBeNull();

    // Returning pointer into document restores view cleanly
    act(() => {
      document.dispatchEvent(new MouseEvent('mouseenter', { bubbles: false, clientX: 250, clientY: 100 }));
    });
    expect(screen.queryByTestId('privacy-protection-overlay')).toBeNull();
  });

  it('enforces inspection shortcut deterrence everywhere without dismiss bypass', () => {
    render(
      <PrivacyProvider>
        <textarea aria-label="Editor" />
      </PrivacyProvider>
    );

    act(() => {
      fireEvent.keyDown(window, { key: 'F12' });
    });

    expect(screen.getByRole('status')).toHaveTextContent(/inspection shortcuts are restricted/i);
  });

  it('keeps PDF iframe unlocked while OS window retains focus, then locks when Alt+Tab drops document focus (FIN-001)', () => {
    vi.useFakeTimers();
    try {
      let focused = true;
      vi.spyOn(document, 'hasFocus').mockImplementation(() => focused);

      render(
        <PrivacyProvider>
          <iframe title="secret.pdf" />
        </PrivacyProvider>
      );

      const frame = screen.getByTitle('secret.pdf');
      act(() => {
        frame.focus();
        window.dispatchEvent(new Event('blur'));
        vi.advanceTimersByTime(10);
      });
      expect(screen.queryByTestId('privacy-protection-overlay')).toBeNull();

      // Simulate Alt+Tab away while iframe holds activeElement
      focused = false;
      act(() => {
        vi.advanceTimersByTime(300);
      });
      expect(screen.getByTestId('privacy-protection-overlay')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('forwards dropped files via bar:external-file-drop without unmasking the blurred overlay (FIN-002)', () => {
    vi.useFakeTimers();
    try {
      const received = [];
      const handler = (e) => received.push(e.detail);
      window.addEventListener('bar:external-file-drop', handler);

      render(
        <PrivacyProvider>
          <div>Hidden Form</div>
        </PrivacyProvider>
      );

      act(() => {
        window.dispatchEvent(new Event('blur'));
        vi.advanceTimersByTime(10);
      });

      const overlay = screen.getByTestId('privacy-protection-overlay');
      const droppedFile = new File(['hello'], 'dropped.txt', { type: 'text/plain' });
      act(() => {
        fireEvent.drop(overlay, { dataTransfer: { files: [droppedFile] } });
      });

      expect(received).toHaveLength(1);
      expect(received[0].name).toBe('dropped.txt');
      // Screen stays locked while blurred
      expect(screen.getByTestId('privacy-protection-overlay')).toBeInTheDocument();
      window.removeEventListener('bar:external-file-drop', handler);
    } finally {
      vi.useRealTimers();
    }
  });
});
