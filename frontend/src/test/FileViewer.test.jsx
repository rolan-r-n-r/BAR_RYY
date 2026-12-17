import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import FileViewer from '../components/FileViewer';

describe('FileViewer XSS Sandboxing', () => {
  beforeEach(() => {
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => 'blob:http://localhost/mock-preview');
      URL.revokeObjectURL = vi.fn();
    }
  });

  it('sandboxes HTML previews strictly with sandbox="" (never allow-same-origin)', () => {
    const htmlBytes = new TextEncoder().encode('<h1>Untrusted</h1><script>alert(1)</script>').buffer;
    render(
      <FileViewer
        fileData={htmlBytes}
        fileName="report.html"
        fileType="text/html"
        onClose={vi.fn()}
        allowDownload={false}
      />
    );

    const frame = screen.getByTitle('report.html');
    expect(frame.tagName).toBe('IFRAME');
    expect(frame.getAttribute('sandbox')).toBe('');
    expect(frame.getAttribute('referrerpolicy')).toBe('no-referrer');
  });
});
