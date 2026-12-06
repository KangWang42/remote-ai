/**
 * Declarative native shell capability negotiation (`grants`),
 * double-rAF splash paint handshake, and safe hot-swap contracts
 * shared by Android, iOS, and Windows WebView2 thin shells.
 */

export type ShellGrant =
  | 'native.storage'
  | 'native.clipboard'
  | 'native.haptics'
  | 'native.file.share'
  | 'native.file.pick'
  | 'native.speech.dictation'
  | 'native.qr.scan'
  | 'native.route.select'
  | 'native.terminal.keyrail'
  | 'native.desktop.open'
  | 'native.notifications'
  | 'native.pdf.view'
  | 'native.window.frameless'
  | 'native.fold.hinge';

export interface ShellEnvironmentDescriptor {
  platform: 'android' | 'ios' | 'windows' | 'web';
  shellVersion: string;
  bundleGeneration: string;
  grants: ReadonlyArray<ShellGrant>;
  safeAreaInsets?: { top: number; right: number; bottom: number; left: number };
  keyboardInset?: number;
  foldHingeRect?: { x: number; y: number; width: number; height: number } | null;
}

export interface RouteGrantRequirement {
  route: string;
  required: ReadonlyArray<ShellGrant>;
  optional: ReadonlyArray<ShellGrant>;
}

export interface SwapSafetyReport {
  safe: boolean;
  reasons: ReadonlyArray<'unsent_draft' | 'active_upload' | 'open_modal' | 'active_dictation'>;
}

export const CONSOLE_ROUTE_GRANTS: ReadonlyArray<RouteGrantRequirement> = [
  {
    route: 'home',
    required: [],
    optional: ['native.route.select', 'native.qr.scan', 'native.notifications', 'native.fold.hinge'],
  },
  {
    route: 'thread',
    required: [],
    optional: [
      'native.clipboard',
      'native.haptics',
      'native.file.pick',
      'native.speech.dictation',
      'native.terminal.keyrail',
      'native.desktop.open',
    ],
  },
  {
    route: 'files',
    required: [],
    optional: ['native.file.share', 'native.pdf.view', 'native.clipboard'],
  },
];

export function evaluateRouteGrants(
  descriptor: Pick<ShellEnvironmentDescriptor, 'grants'>,
  requirement: RouteGrantRequirement,
): { allowed: boolean; missingRequired: ShellGrant[]; activeOptional: ShellGrant[] } {
  const granted = new Set<ShellGrant>(descriptor.grants);
  const missingRequired = requirement.required.filter((g) => !granted.has(g));
  const activeOptional = requirement.optional.filter((g) => granted.has(g));
  return {
    allowed: missingRequired.length === 0,
    missingRequired,
    activeOptional,
  };
}
