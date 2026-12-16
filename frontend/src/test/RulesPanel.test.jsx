import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import RulesPanel, { validatePasswordInput } from '../components/RulesPanel';

const baseRules = {
  storageMode: 'server',
  maxViews: 1,
  expiryValue: 0,
  expiryUnit: 'minutes',
  expiryMinutes: 0,
  password: '',
  webhookUrl: '',
  viewOnly: false,
  requireOtp: false,
  otpEmails: [],
  viewRefreshMinutes: 0,
  autoRefreshSeconds: 0,
};

describe('RulesPanel (FE-003)', () => {
  it('renders ToggleRow without invalid nested <label> elements', () => {
    render(<RulesPanel rules={baseRules} onRulesChange={vi.fn()} />);

    const labels = Array.from(document.querySelectorAll('label'));
    expect(labels.length).toBeGreaterThan(0);
    for (const lbl of labels) {
      expect(lbl.querySelector('label')).toBeNull();
    }
  });

  it('allows maxViews up to 100 matching backend SealRequest', () => {
    const onRulesChange = vi.fn();
    render(<RulesPanel rules={{ ...baseRules, maxViews: 10 }} onRulesChange={onRulesChange} />);

    const incBtn = screen.getByRole('button', { name: /Increase/i });
    expect(incBtn).not.toBeDisabled();
    fireEvent.click(incBtn);
    expect(onRulesChange).toHaveBeenCalledWith(expect.objectContaining({ maxViews: 11 }));
  });

  it('clamps expiry to 30 days (43,200 minutes) and shows inline cap message', () => {
    const onRulesChange = vi.fn();
    render(<RulesPanel rules={{ ...baseRules, expiryUnit: 'days', expiryValue: 1 }} onRulesChange={onRulesChange} />);

    const expiryInput = screen.getByLabelText('Expiry value');
    fireEvent.change(expiryInput, { target: { value: '60' } });

    expect(onRulesChange).toHaveBeenCalledWith(
      expect.objectContaining({ expiryUnit: 'days', expiryValue: 30, expiryMinutes: 43200 })
    );
    expect(screen.getByRole('status')).toHaveTextContent(/43,200 minutes/i);
  });

  it('validates password rules inline and disables View Threshold when maxViews === 1', () => {
    render(<RulesPanel rules={{ ...baseRules, maxViews: 1, password: 'weak' }} onRulesChange={vi.fn()} />);

    expect(screen.getByRole('alert')).toHaveTextContent(/at least 8 characters/i);
    expect(screen.getByRole('button', { name: /View Threshold/i })).toBeDisabled();
  });

  it('validatePasswordInput accepts valid mixed-class passwords and rejects weak ones (POST-IMPL-004)', () => {
    expect(validatePasswordInput('')).toBeNull();
    expect(validatePasswordInput('short')).toMatch(/at least 8/i);
    expect(validatePasswordInput('alllowercase')).toMatch(/at least 2/i);
    expect(validatePasswordInput('StrongPass1!')).toBeNull();
  });
});
