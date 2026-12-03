import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';

// Mirrors engine/gravityguard_engine/pause_switch.py (same file, same JSON schema).
export const DEFAULT_PAUSE_MINUTES = 120;
export const MAX_PAUSE_MINUTES = 480;

export interface PauseState {
  until: number;
  minutes: number;
  reason: string;
  since: number;
  remaining: number;
}

export function pauseFlagPath(): string {
  const override = process.env.GRAVITYGUARD_PAUSE_FILE;
  return override ? override : path.join(os.homedir(), '.gravityguard', 'pause.json');
}

export function disabledFlagPath(): string {
  const override = process.env.GRAVITYGUARD_DISABLED_FILE;
  return override ? override : path.join(os.homedir(), '.gravityguard', 'disabled');
}

export function antigravityConfigPath(): string {
  return path.join(os.homedir(), '.gemini', 'config', 'config.json');
}

export function pauseFor(minutes: number = DEFAULT_PAUSE_MINUTES, reason = '', nowSec?: number): Omit<PauseState, 'remaining'> {
  const mins = Math.max(1, Math.min(Math.trunc(Number(minutes)) || DEFAULT_PAUSE_MINUTES, MAX_PAUSE_MINUTES));
  const start = nowSec ?? Date.now() / 1000;
  const state = { until: start + mins * 60, minutes: mins, reason: reason.slice(0, 200), since: start };
  const file = pauseFlagPath();
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(state), 'utf-8');
  return state;
}

export function resumeNow(): boolean {
  try {
    fs.unlinkSync(pauseFlagPath());
    return true;
  } catch {
    return false;
  }
}

export function pauseStatus(nowSec?: number): PauseState | null {
  try {
    const state = JSON.parse(fs.readFileSync(pauseFlagPath(), 'utf-8'));
    const until = Number(state.until);
    if (!Number.isFinite(until)) return null;
    const left = until - (nowSec ?? Date.now() / 1000);
    if (left <= 0) return null;
    return { ...state, until, remaining: Math.floor(left) };
  } catch {
    return null;
  }
}

export function remainingMinutes(state: Pick<PauseState, 'remaining'>): number {
  return Math.max(1, Math.ceil(state.remaining / 60));
}

export function getAntigravityPluginEnabled(): boolean | null {
  try {
    const cfgPath = antigravityConfigPath();
    if (fs.existsSync(cfgPath)) {
      const content = fs.readFileSync(cfgPath, 'utf-8');
      const cfg = JSON.parse(content);
      const enabled = cfg?.plugins?.gravityguard?.enabled;
      if (typeof enabled === 'boolean') {
        return enabled;
      }
    }
  } catch {
    // Ignore read or parse errors
  }
  return null;
}

export function setAntigravityPluginEnabled(enabled: boolean): void {
  try {
    const cfgPath = antigravityConfigPath();
    let cfg: Record<string, any> = {};
    if (fs.existsSync(cfgPath)) {
      try {
        cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf-8'));
      } catch {
        cfg = {};
      }
    }
    if (!cfg || typeof cfg !== 'object' || Array.isArray(cfg)) {
      cfg = {};
    }
    if (!cfg.plugins || typeof cfg.plugins !== 'object' || Array.isArray(cfg.plugins)) {
      cfg.plugins = {};
    }
    if (!cfg.plugins.gravityguard || typeof cfg.plugins.gravityguard !== 'object' || Array.isArray(cfg.plugins.gravityguard)) {
      cfg.plugins.gravityguard = {};
    }
    cfg.plugins.gravityguard.enabled = enabled;
    fs.mkdirSync(path.dirname(cfgPath), { recursive: true });
    fs.writeFileSync(cfgPath, JSON.stringify(cfg, null, 2), 'utf-8');
  } catch (err) {
    console.error('[GravityGuard] Failed to update Antigravity config.json:', err);
  }
}

export function isMasterDisabled(): boolean {
  if (fs.existsSync(disabledFlagPath())) {
    return true;
  }
  const enabled = getAntigravityPluginEnabled();
  if (enabled === false) {
    return true;
  }
  if (pauseStatus() !== null) {
    return true;
  }
  return false;
}

export function disableMaster(): void {
  const dPath = disabledFlagPath();
  fs.mkdirSync(path.dirname(dPath), { recursive: true });
  fs.writeFileSync(dPath, '', 'utf-8');
  setAntigravityPluginEnabled(false);
}

export function enableMaster(): void {
  try {
    const dPath = disabledFlagPath();
    if (fs.existsSync(dPath)) {
      fs.unlinkSync(dPath);
    }
  } catch {
    // Ignore error if file doesn't exist
  }
  resumeNow();
  setAntigravityPluginEnabled(true);
}

export function toggleMasterKillswitch(): boolean {
  if (isMasterDisabled()) {
    enableMaster();
    return true; // Now ACTIVE
  } else {
    disableMaster();
    return false; // Now DISABLED
  }
}
