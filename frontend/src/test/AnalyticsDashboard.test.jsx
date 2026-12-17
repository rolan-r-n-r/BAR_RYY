import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import AnalyticsDashboard from '../components/AnalyticsDashboard';
import axios from '../config/axios';

vi.mock('../config/axios', () => ({
  default: {
    get: vi.fn(),
    defaults: { baseURL: '' },
  },
}));

describe('AnalyticsDashboard (BUG-004)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('uses relative /analytics/:token path (never hardcoded localhost:8000) and displays Countries', async () => {
    axios.get.mockResolvedValueOnce({
      data: {
        file: { filename: 'secret.pdf', current_views: 1, max_views: 5, view_only: false },
        access_logs: [],
        total_accesses: 1,
        unique_ips: 1,
        countries: ['IN'],
        device_types: { Desktop: 1 },
      },
    });

    render(<AnalyticsDashboard token="tok-abc" analyticsKey="key-123" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('Countries')).toBeInTheDocument();
    });

    expect(axios.get).toHaveBeenCalledWith('/analytics/tok-abc', {
      headers: { 'X-Analytics-Key': 'key-123' },
    });
    expect(screen.queryByText('Counties')).toBeNull();
    const tableWrapper = document.querySelector('table')?.parentElement;
    expect(tableWrapper?.className).toContain('overflow-x-auto');
  });

  it('exposes dialog ARIA semantics, accessible buttons, and closes on Escape (AUD-017, AUD-018)', async () => {
    const onClose = vi.fn();
    axios.get.mockResolvedValueOnce({
      data: {
        file: { filename: 'audit.pdf', current_views: 1, max_views: 3, view_only: false },
        access_logs: [],
        total_accesses: 1,
        unique_ips: 1,
        countries: [],
        device_types: {},
      },
    });

    render(<AnalyticsDashboard token="tok-aria" analyticsKey="key-aria" onClose={onClose} />);
    const dialog = await screen.findByRole('dialog', { name: /^Analytics$/i });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    expect(screen.getByRole('button', { name: /Refresh analytics/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Close analytics dashboard/i })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
