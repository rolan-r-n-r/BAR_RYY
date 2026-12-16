import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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
  });
});
