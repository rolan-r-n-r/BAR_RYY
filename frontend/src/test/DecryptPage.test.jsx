import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import DecryptPage from '../components/DecryptPage';

describe('DecryptPage Component', () => {
  it('renders decrypt title, upload section, and onBack button', () => {
    const handleBack = vi.fn();
    render(<DecryptPage onBack={handleBack} />);

    expect(screen.getByText(/Decrypt \.BAR File/i)).toBeInTheDocument();
    expect(screen.getByText(/Click to select \.bar file/i)).toBeInTheDocument();

    const backBtn = screen.getByRole('button', { name: /Back to Create/i });
    expect(backBtn).toBeInTheDocument();
    fireEvent.click(backBtn);
    expect(handleBack).toHaveBeenCalled();
  });

  it('rejects files that do not end with .bar extension', () => {
    render(<DecryptPage onBack={vi.fn()} />);

    const input = document.querySelector('input[type="file"]');
    expect(input).toBeInTheDocument();

    const invalidFile = new File(['dummy'], 'test.txt', { type: 'text/plain' });
    fireEvent.change(input, { target: { files: [invalidFile] } });

    expect(screen.getByText(/Please select a \.bar file/i)).toBeInTheDocument();
  });

  it('renders parsed .bar metadata in high-contrast dark ink (FE-002) and stateless note (BUG-008)', async () => {
    render(<DecryptPage onBack={vi.fn()} />);
    const meta = {
      filename: 'audit.txt',
      created_at: '2026-12-16T12:00:00Z',
      storage_mode: 'server',
      password_protected: false,
      max_views: 3,
      current_views: 1,
    };
    const barPayload = `BAR_FILE_V1\n${btoa(JSON.stringify({ metadata: meta }))}`;
    const barFile = new File([barPayload], 'audit.bar', { type: 'application/octet-stream' });
    // Ensure File.text() exists in jsdom
    if (!barFile.text) {
      barFile.text = async () => barPayload;
    }

    const input = document.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [barFile] } });

    await waitFor(() => {
      expect(screen.getByText('Server-Side')).toBeInTheDocument();
    });

    const modeValue = screen.getByText('Server-Side');
    expect(modeValue.style.color).toBe('rgb(42, 32, 24)');
    expect(screen.getByText(/decrypted statelessly without enforcing server view limits/i)).toBeInTheDocument();
  });

  it('accepts uppercase .BAR filenames and renders password input when local metadata is unavailable (AUD-009, AUD-014)', async () => {
    render(<DecryptPage onBack={vi.fn()} />);

    const unparseableFile = new File(['opaque-bytes'], 'REPORT.BAR', { type: 'application/octet-stream' });
    if (!unparseableFile.text) {
      unparseableFile.text = async () => 'opaque-bytes';
    }

    const input = document.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [unparseableFile] } });

    await waitFor(() => {
      expect(screen.getByText('REPORT.BAR')).toBeInTheDocument();
    });
    expect(screen.getByLabelText('Decryption password')).toBeInTheDocument();
    expect(screen.getByText(/Ready to decrypt/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Decrypt & Download/i })).not.toBeDisabled();
  });
});
