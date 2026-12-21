import { useState, useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import {
  Command,
  User,
  ChevronDown,
  Monitor,
  LogOut,
  RefreshCw,
  MapPin,
  DoorClosed,
  Fingerprint,
  KeyRound,
  Settings as SettingsIcon,
  Building2,
  ChefHat,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { Button, Input } from './ui';
import { useRootStore } from '../store/root-store';
import { usePOSStore } from '../store/pos-store';
import type { RootState } from '../store/root-store';
import { logout } from '../lib/auth-api';
import { showToast } from './ui/toast';
import { getTerminals } from '../lib/terminal-api';
import { call } from '../lib/frappe-sdk';
import { canSwitchTerminal } from '../lib/branch-scope';
import TerminalSwitchDialog from './TerminalSwitchDialog';
import {
  canAccessDeskAndTerminalSwitch,
  canAccessSettings,
  canCloseShift,
  isWaiterOnly,
} from '../lib/role-utils';
import { getCurrentPosOpenEntry } from '../lib/pos-opening-api';
import POSClosingDialog from './POSClosingDialog';
import { extractFrappeServerError } from '../lib/utils';
import ResetPinDialog from './ResetPinDialog';

const Header = () => {
  const [showUserMenu, setShowUserMenu] = useState(false);
  const userMenuRef = useRef<HTMLDivElement>(null);
  const user = useRootStore((state: RootState) => state.user);
  const [showClosingDialog, setShowClosingDialog] = useState(false);
  const [closingEntryName, setClosingEntryName] = useState<string | null>(null);
  const [endShiftLoading, setEndShiftLoading] = useState(false);
  const [showResetPin, setShowResetPin] = useState(false);
  const [showTerminalSwitch, setShowTerminalSwitch] = useState(false);
  // Whether this user has anywhere to switch TO. Fetched once; the answer
  // decides whether the control exists at all, so it can't wait until the
  // menu is opened.
  const [canSwitchTill, setCanSwitchTill] = useState(false);
  // May this user open the kitchen screens too? Server-decided, the same rule
  // the /Mosaic landing uses to offer the POS (2026-12-21).
  const [canOpenKitchen, setCanOpenKitchen] = useState(false);
  const canSeeAdminActions = canAccessDeskAndTerminalSwitch(user);
  const canOpenSettings = canAccessSettings(user);
  // Waiter-only users don't manage shifts — the cashier opens/closes the day.
  const waiterMode = isWaiterOnly(user);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const {
    searchQuery,
    setSearchQuery,
    terminalName,
    terminalBranch,
    terminalPosProfile,
    terminalDescription,
    selectedRoom,
    activeOrders,
  } = usePOSStore();
  const { orderSearchQuery, setOrderSearchQuery } = useRootStore();
  const [orderSearchInput, setOrderSearchInput] = useState(orderSearchQuery);

  // Determine placeholder and handlers based on route
  let searchPlaceholder = 'Search orders, menu items, or customers...';
  let searchValue: string | undefined = undefined;
  let searchOnChange: ((e: React.ChangeEvent<HTMLInputElement>) => void) | undefined = undefined;
  if (location.pathname === '/orders') {
    searchPlaceholder = 'Search Orders';
    searchValue = orderSearchInput;
    searchOnChange = (e) => setOrderSearchInput(e.target.value);
  } else if (location.pathname === '/') {
    searchPlaceholder = 'Search Menu';
    searchValue = searchQuery;
    searchOnChange = (e) => setSearchQuery(e.target.value);
  }

  // Debounce order search
  useEffect(() => {
    if (location.pathname !== '/orders') return;
    const handler = setTimeout(() => {
      setOrderSearchQuery(orderSearchInput);
    }, 300);
    return () => clearTimeout(handler);
  }, [orderSearchInput, setOrderSearchQuery, location.pathname]);

  // Keep input in sync with store (if cleared elsewhere)
  useEffect(() => {
    if (location.pathname === '/orders') {
      setOrderSearchInput(orderSearchQuery);
    }
  }, [location.pathname, orderSearchQuery]);

  // Handle clicks outside of menus
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(event.target as Node)) {
        setShowUserMenu(false);
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, []);

  const handleUserMenuToggle = () => {
    setShowUserMenu(!showUserMenu);
  };

  const handleLogout = async () => {
    try {
      await logout();
      // Land on /pos as guest → App.tsx renders the new BiometricLogin
      window.location.href = '/pos';
    } catch {
      showToast.error('Failed to logout. Please try again.');
    }
  };

  const handleClearCache = () => {
    // Preserve terminal registration, clear everything else
    const savedTerminal = localStorage.getItem('ury_pos_terminal');
    localStorage.clear();
    if (savedTerminal) {
      localStorage.setItem('ury_pos_terminal', savedTerminal);
    }
    sessionStorage.clear();
    window.location.reload();
  };

  // Does this user have more than one till? Decides whether the switcher is
  // offered. Deliberately NOT role-gated (it used to be captain+): a cashier
  // listed on two branches has a real reason to switch and had no way to.
  // The server re-checks branch access on the switch itself.
  useEffect(() => {
    let cancelled = false;
    getTerminals()
      .then((list) => {
        if (!cancelled) setCanSwitchTill(canSwitchTerminal(list));
      })
      .catch(() => {
        // Failing to list tills just means no switcher; every other POS
        // screen still works, so this is not worth an error here.
        if (!cancelled) setCanSwitchTill(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    call
      .get<{ message: { kitchen?: number } }>(
        'ury.ury.api.ury_kds_access.get_my_destinations'
      )
      .then((res) => {
        if (!cancelled) setCanOpenKitchen(Boolean(res?.message?.kitchen));
      })
      .catch(() => {
        // No link is the safe answer; the POS itself is unaffected.
        if (!cancelled) setCanOpenKitchen(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const openTerminalSwitch = () => {
    setShowUserMenu(false);
    setShowTerminalSwitch(true);
  };

  const handleEndShift = async () => {
    setShowUserMenu(false);
    setEndShiftLoading(true);
    try {
      // Look up whichever open POS Opening Entry belongs to this
      // session's terminal (per-terminal + per-user scoping rules are
      // enforced server-side — see CLAUDE.md "Fixes log" 2026-04-08).
      const entry = await getCurrentPosOpenEntry(terminalName);
      if (!entry?.name) {
        showToast.error({
          title: 'No Open Shift',
          description:
            'No open POS Opening Entry found for this terminal. Nothing to close.',
        });
        return;
      }
      setClosingEntryName(entry.name);
      setShowClosingDialog(true);
    } catch (err) {
      const parsed = extractFrappeServerError(
        err,
        'Failed to look up your open shift.'
      );
      showToast.error({
        title: parsed.title || 'End Shift Failed',
        description: parsed.message,
      });
    } finally {
      setEndShiftLoading(false);
    }
  };


  return (
    <header className="bg-white border-b border-gray-200">
      <div className="flex items-center justify-between h-16 px-3 sm:px-6">
        {/* Logo */}
        <div className="flex items-center shrink-0">
        <Link to="/" className="flex items-center space-x-3">
            <img
              src="/assets/ury/pos/ury_pos.png"
              alt="URY POS"
              className="h-8 sm:h-10 w-auto"
            />
          </Link>
          {terminalName && (
            // "terminal · branch · profile" chip so the cashier can see
            // at a glance exactly what context they're ringing in.
            // Hidden on small screens (info is in the avatar dropdown).
            // See CLAUDE.md "Fixes log" 2026-04-08.
            // Clicking the chip is the discoverable way to switch; the
            // user menu carries the same action for completeness.
            <span
              role={canSwitchTill ? 'button' : undefined}
              tabIndex={canSwitchTill ? 0 : undefined}
              onClick={canSwitchTill ? openTerminalSwitch : undefined}
              onKeyDown={
                canSwitchTill
                  ? (e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        openTerminalSwitch();
                      }
                    }
                  : undefined
              }
              className={[
                'ml-3 hidden lg:inline-flex items-center gap-1.5 text-xs font-medium',
                'text-gray-700 bg-gray-100 border border-gray-200 rounded-md px-2.5 py-1',
                canSwitchTill
                  ? 'cursor-pointer hover:bg-gray-200 hover:border-gray-300 transition-colors'
                  : '',
              ].join(' ')}
              title={
                canSwitchTill
                  ? `${terminalDescription ? terminalDescription + ' — ' : ''}Click to switch till`
                  : terminalDescription || undefined
              }
            >
              <Monitor className="w-3 h-3 text-gray-500" />
              <span>{terminalName}</span>
              {terminalBranch && (
                <>
                  <span className="text-gray-400">·</span>
                  <span>{terminalBranch}</span>
                </>
              )}
              {terminalPosProfile && (
                <>
                  <span className="text-gray-400">·</span>
                  <span>{terminalPosProfile}</span>
                </>
              )}
            </span>
          )}
        </div>

        {/* Search Bar */}
        <div className="px-3 sm:px-4 py-2 flex-1 flex items-center min-w-0 max-w-2xl mx-2 sm:mx-6 bg-gray-50 hover:bg-gray-100 border border-input rounded-md">
            <Input
              ref={searchInputRef}
              placeholder={searchPlaceholder}
              className="h-fit p-0 w-full bg-transparent border-0 focus:outline-none focus-visible:ring-0 focus-visible:ring-offset-0"
              value={searchValue}
              onChange={searchOnChange}
            />
            <div className="hidden sm:flex items-center gap-2 text-gray-400">
              <Command className="w-4 h-4" />
              <span>K</span>
            </div>
        </div>

        {/* Right side actions */}
        <div className="flex items-center space-x-4 shrink-0">
          {/* User menu */}
          <div className="relative" ref={userMenuRef}>
            <Button
              onClick={handleUserMenuToggle}
              variant="ghost"
              className="flex items-center space-x-2 px-2 sm:px-3 text-gray-600 hover:text-gray-900"
            >
              <div className="w-8 h-8 bg-primary-500 rounded-full flex items-center justify-center shrink-0">
                <User className="w-4 h-4 text-white" />
              </div>
              <span className="hidden sm:inline text-sm font-medium max-w-[10rem] truncate">{user?.full_name || 'User'}</span>
              <ChevronDown className="hidden sm:block w-4 h-4" />
            </Button>

            {/* User dropdown */}
            {showUserMenu && (
              <div className="absolute right-0 mt-2 w-56 bg-white rounded-lg shadow-lg border border-gray-200 z-50">
                <div className="p-4 border-b border-gray-200">
                  <p className="text-sm font-medium text-gray-900">{user?.full_name || 'User'}</p>
                  <p className="text-sm text-gray-500">{user?.name || ''}</p>
                  {terminalName && (
                    <div className="flex items-center gap-1.5 mt-2 text-xs text-blue-600 bg-blue-50 rounded-md px-2 py-1">
                      <Monitor className="w-3 h-3" />
                      <span className="font-medium">{terminalName}</span>
                      {terminalBranch && (
                        <span className="text-blue-400">· {terminalBranch}</span>
                      )}
                    </div>
                  )}
                  {terminalPosProfile && (
                    <div className="flex items-center gap-1.5 mt-1 text-xs text-gray-500">
                      <span className="w-3 h-3 inline-block" />
                      <span>POS Profile: {terminalPosProfile}</span>
                    </div>
                  )}
                  {selectedRoom && (
                    <div className="flex items-center gap-1.5 mt-1 text-xs text-gray-500">
                      <MapPin className="w-3 h-3" />
                      <span>{selectedRoom}</span>
                    </div>
                  )}
                  {terminalDescription && (
                    <div className="mt-2 text-xs text-gray-400 italic">
                      {terminalDescription}
                    </div>
                  )}
                </div>
                <div className="py-2">
                  {/* Switch Till is offered to ANYONE with more than one
                      accessible till — a cashier listed on two branches
                      needs it most, and used to have no way to switch. The
                      server re-checks branch access on the switch itself. */}
                  {canSwitchTill && (
                    <Button
                      variant="ghost"
                      className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                      onClick={openTerminalSwitch}
                    >
                      <Building2 className="w-4 h-4 mr-3" />
                      Switch Till
                    </Button>
                  )}
                  {canOpenKitchen && (
                    <Button
                      variant="ghost"
                      className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                      onClick={() => (window.location.href = '/Mosaic')}
                    >
                      <ChefHat className="w-4 h-4 mr-3" />
                      Kitchen Screens
                    </Button>
                  )}
                  {/* Desk access and biometric enrolment stay admin-ish —
                      cashiers don't see them. See role-utils.ts
                      canAccessDeskAndTerminalSwitch. */}
                  {canSeeAdminActions && (
                    <>
                      <Button
                        variant="ghost"
                        className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                        onClick={() => (window.location.href = '/app')}
                      >
                        <Monitor className="w-4 h-4 mr-3" />
                        Switch To Desk
                      </Button>
                      <Button
                        variant="ghost"
                        className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                        onClick={() => {
                          setShowUserMenu(false);
                          navigate('/biometric-enrollment');
                        }}
                      >
                        <Fingerprint className="w-4 h-4 mr-3" />
                        Enroll Biometrics
                      </Button>
                    </>
                  )}
                  {/* Settings — Administrator / System Manager / URY Manager
                      only (canAccessSettings, tighter than the admin-ish
                      gate above, which also lets captains in). Holds
                      branch-wide configuration checks. */}
                  {canOpenSettings && (
                    <Button
                      variant="ghost"
                      className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                      onClick={() => {
                        setShowUserMenu(false);
                        navigate('/settings');
                      }}
                    >
                      <SettingsIcon className="w-4 h-4 mr-3" />
                      Settings
                    </Button>
                  )}
                  {/* End Shift is ExPOS Manager only as of 2026-08-05
                      (previously every billing user, with a soft warning
                      for non-captains). Hidden rather than shown-and-
                      refused: offering a control that always fails just
                      teaches people to ignore errors. The dialog itself
                      also refuses, which covers the other four routes into
                      it. See CLAUDE.md "Fixes log" 2026-08-05. */}
                  {!waiterMode && canCloseShift(user) && (
                    <Button
                      variant="ghost"
                      className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                      onClick={handleEndShift}
                      disabled={endShiftLoading}
                    >
                      <DoorClosed className="w-4 h-4 mr-3" />
                      {endShiftLoading ? 'Loading…' : 'End Shift'}
                    </Button>
                  )}
                  {/* Reset PIN — visible to every signed-in user; backend
                      friendly-rejects if they don't have an enrollment. */}
                  <Button
                    variant="ghost"
                    className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                    onClick={() => {
                      setShowUserMenu(false);
                      setShowResetPin(true);
                    }}
                  >
                    <KeyRound className="w-4 h-4 mr-3" />
                    Reset PIN
                  </Button>
                  <Button
                    variant="ghost"
                    className="flex justify-start items-center w-full px-4 py-2 text-sm text-gray-700 hover:bg-gray-100 transition-colors"
                    onClick={handleClearCache}
                  >
                    <RefreshCw className="w-4 h-4 mr-3" />
                    Clear Cache
                  </Button>
                  <Button
                    variant="ghost"
                    className="flex justify-start items-center w-full px-4 py-2 text-sm text-red-600 hover:bg-red-50 hover:text-red-700 transition-colors"
                    onClick={handleLogout}
                  >
                    <LogOut className="w-4 h-4 mr-3" />
                    Logout
                  </Button>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
      {showClosingDialog && closingEntryName && (
        <POSClosingDialog
          openingEntry={closingEntryName}
          onCancel={() => {
            setShowClosingDialog(false);
            setClosingEntryName(null);
          }}
          onClosed={() => {
            // Shift closed — reload so the POSOpeningProvider kicks
            // back in and prompts for a new opening entry. Matches the
            // same pattern used by ShiftHoursBanner.
            setShowClosingDialog(false);
            setClosingEntryName(null);
            window.location.reload();
          }}
        />
      )}
      <ResetPinDialog open={showResetPin} onClose={() => setShowResetPin(false)} />
      <TerminalSwitchDialog
        isOpen={showTerminalSwitch}
        onClose={() => setShowTerminalSwitch(false)}
        currentTerminal={terminalName}
        cartItemCount={activeOrders?.length || 0}
      />
    </header>
  );
};

export default Header;
