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

  it('resets server-only fields when switching back to Client-Side mode (AUD-004)', () => {
    const onRulesChange = vi.fn();
    render(
      <RulesPanel
        rules={{
          ...baseRules,
          storageMode: 'server',
          maxViews: 5,
          viewOnly: true,
          requireOtp: true,
          otpEmails: ['alice@example.com'],
          viewRefreshMinutes: 5,
          autoRefreshSeconds: 30,
        }}
        onRulesChange={onRulesChange}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /Client-Side/i }));
    expect(onRulesChange).toHaveBeenCalledWith(
      expect.objectContaining({
        storageMode: 'client',
        maxViews: 1,
        viewOnly: false,
        requireOtp: false,
        otpEmails: [],
        viewRefreshMinutes: 0,
        autoRefreshSeconds: 0,
      })
    );
  });

  it('stays on Auto-Refresh when Disabled (0) is selected instead of snapping back to View Threshold (AUD-005)', () => {
    function Harness() {
      const [rules, setRules] = React.useState({
        ...baseRules,
        storageMode: 'server',
        maxViews: 3,
      });
      return <RulesPanel rules={rules} onRulesChange={setRules} />;
    }

    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /Auto-Refresh/i }));

    const autoSelect = screen.getByLabelText('Auto-refresh interval');
    expect(autoSelect).toHaveValue('30');

    fireEvent.change(autoSelect, { target: { value: '0' } });
    expect(screen.getByLabelText('Auto-refresh interval')).toHaveValue('0');
    expect(screen.queryByLabelText('View threshold duration')).not.toBeInTheDocument();
  });

  it('shows inline warning when Require Email OTP is enabled without emails (AUD-013)', () => {
    render(
      <RulesPanel
        rules={{ ...baseRules, storageMode: 'server', requireOtp: true, otpEmails: [] }}
        onRulesChange={vi.fn()}
      />
    );
    expect(screen.getByRole('alert')).toHaveTextContent(/at least one authorized email/i);
  });

  it('toggles password visibility via Show/Hide button (AUD-027)', () => {
    render(<RulesPanel rules={{ ...baseRules, password: 'Secret123!' }} onRulesChange={vi.fn()} />);

    const pwInput = screen.getByLabelText('Container password');
    expect(pwInput).toHaveAttribute('type', 'password');

    const toggleBtn = screen.getByRole('button', { name: /Toggle visibility/i });
    expect(toggleBtn).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(toggleBtn);
    expect(pwInput).toHaveAttribute('type', 'text');
    expect(toggleBtn).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(toggleBtn);
    expect(pwInput).toHaveAttribute('type', 'password');
    expect(toggleBtn).toHaveAttribute('aria-pressed', 'false');
  });
});
