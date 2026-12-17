import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { HelmetProvider } from 'react-helmet-async';
import SharePage from '../components/SharePage';
import axios from '../config/axios';

vi.mock('../config/axios', () => ({
  default: {
    post: vi.fn(),
    get: vi.fn(),
    defaults: { baseURL: '' },
  },
}));

describe('SharePage Security (SEC-002)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders view-only XML content inside escaped <pre> instead of unsandboxed iframe', async () => {
    const xhtmlPayload = '<html xmlns="http://www.w3.org/1999/xhtml"><script>window.__xss=1</script></html>';
    const encoder = new TextEncoder();
    const bytes = encoder.encode(xhtmlPayload).buffer;

    axios.post.mockResolvedValueOnce({
      data: bytes,
      headers: {
        'content-type': 'application/xml',
        'x-bar-filename': 'evil.xml',
        'x-bar-views-remaining': '1',
        'x-bar-should-destroy': 'false',
        'x-bar-view-only': 'true',
        'x-bar-auto-refresh-seconds': '0',
      },
    });

    render(
      <HelmetProvider>
        <SharePage token="test-token-123" />
      </HelmetProvider>
    );

    const accessBtn = screen.getByRole('button', { name: /Access File/i });
    fireEvent.click(accessBtn);

    await waitFor(() => {
      expect(screen.getByText(/evil\.xml/i)).toBeInTheDocument();
    });

    expect(document.querySelector('iframe')).toBeNull();
    const pre = document.querySelector('pre');
    expect(pre).not.toBeNull();
    expect(pre.textContent).toContain('<script>window.__xss=1</script>');
    expect(window.__xss).toBeUndefined();
  });

  it('revokes Blob object URL on unmount (FE-001) and clears preview via autoRefresh timer without reload (BUG-007)', async () => {
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    const createSpy = vi.fn(() => 'blob:http://localhost/test-blob-1');
    const revokeSpy = vi.fn();
    URL.createObjectURL = createSpy;
    URL.revokeObjectURL = revokeSpy;

    try {
      axios.post.mockResolvedValueOnce({
        data: new Uint8Array([1, 2, 3, 4]).buffer,
        headers: {
          'content-type': 'image/png',
          'x-bar-filename': 'photo.png',
          'x-bar-views-remaining': '1',
          'x-bar-should-destroy': 'false',
          'x-bar-view-only': 'true',
          'x-bar-auto-refresh-seconds': '1',
        },
      });

      const { unmount } = render(
        <HelmetProvider>
          <SharePage token="tok-blob-test" />
        </HelmetProvider>
      );

      fireEvent.click(screen.getByRole('button', { name: /Access File/i }));

      await waitFor(() => {
        expect(screen.getByAltText('photo.png')).toBeInTheDocument();
      });
      expect(createSpy).toHaveBeenCalledTimes(1);

      // Wait for auto-refresh timer (1s) to clear preview and revoke Blob URL
      await waitFor(() => {
        expect(revokeSpy).toHaveBeenCalledWith('blob:http://localhost/test-blob-1');
      }, { timeout: 2500 });

      unmount();
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  });

  it('allows clicking inside an embedded preview without triggering a duplicate ContentProtection curtain (FIN-001, FIN-003)', async () => {
    const encoder = new TextEncoder();
    axios.post.mockResolvedValueOnce({
      data: encoder.encode('Sensitive plain text').buffer,
      headers: {
        'content-type': 'text/plain',
        'x-bar-filename': 'notes.txt',
        'x-bar-views-remaining': '1',
        'x-bar-should-destroy': 'false',
        'x-bar-view-only': 'true',
        'x-bar-auto-refresh-seconds': '0',
      },
    });

    render(
      <HelmetProvider>
        <SharePage token="tok-no-duplicate-blur" />
      </HelmetProvider>
    );

    fireEvent.click(screen.getByRole('button', { name: /Access File/i }));
    await waitFor(() => expect(screen.getByText(/Sensitive plain text/i)).toBeInTheDocument());

    fireEvent(window, new Event('blur'));
    fireEvent(document, new Event('mouseleave'));
    expect(screen.queryByText(/Protected Content Hidden/i)).toBeNull();
  });
});
