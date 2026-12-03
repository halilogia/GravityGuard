import * as vscode from 'vscode';
import {
  isMasterDisabled,
  enableMaster,
  disableMaster,
  toggleMasterKillswitch
} from './pause_control';

export function registerPauseUi(context: vscode.ExtensionContext): { refresh: () => void } {
  const item = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 99);
  item.command = 'gravityguard.toggleAll';

  const refresh = (): void => {
    const disabled = isMasterDisabled();
    if (disabled) {
      item.text = `$(circle-slash) GG: Kapalı`;
      item.tooltip = 'GravityGuard tamamen kapalı (kancalar, kurallar ve motor pasif). Tek tıkla aç.';
      item.backgroundColor = new vscode.ThemeColor('statusBarItem.warningBackground');
    } else {
      item.text = `$(shield) GG: Aktif`;
      item.tooltip = 'GravityGuard devrede. Tek tıkla kapat.';
      item.backgroundColor = undefined;
    }
  };

  const handleToggle = (): void => {
    const isNowActive = toggleMasterKillswitch();
    refresh();
    if (isNowActive) {
      vscode.window.setStatusBarMessage('GravityGuard tamamen açıldı (Aktif).', 3000);
    } else {
      vscode.window.setStatusBarMessage('GravityGuard tamamen kapatıldı (Pasif).', 3000);
    }
  };

  const handleDisable = (): void => {
    disableMaster();
    refresh();
    vscode.window.setStatusBarMessage('GravityGuard tamamen kapatıldı (Pasif).', 3000);
  };

  const handleEnable = (): void => {
    enableMaster();
    refresh();
    vscode.window.setStatusBarMessage('GravityGuard tamamen açıldı (Aktif).', 3000);
  };

  refresh();
  item.show();
  const timer = setInterval(refresh, 5000);

  context.subscriptions.push(
    item,
    { dispose: () => clearInterval(timer) },
    vscode.commands.registerCommand('gravityguard.pause', handleDisable),
    vscode.commands.registerCommand('gravityguard.resume', handleEnable),
    vscode.commands.registerCommand('gravityguard.togglePause', handleToggle),
    vscode.commands.registerCommand('gravityguard.toggleAll', handleToggle)
  );

  return { refresh };
}
