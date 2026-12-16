import * as React from 'react';
import {Link as RouterLink, Route, Routes, useLocation, useSearchParams} from 'react-router-dom';

import {createTheme, styled, Theme, ThemeProvider} from '@mui/material/styles';
import Link from '@mui/material/Link';
import MuiDrawer from '@mui/material/Drawer';
import Box from '@mui/material/Box';
import MuiAppBar, {AppBarProps as MuiAppBarProps} from '@mui/material/AppBar';
import Toolbar from '@mui/material/Toolbar';
import List from '@mui/material/List';
import Typography from '@mui/material/Typography';
import Divider from '@mui/material/Divider';
import Avatar from '@mui/material/Avatar';
import IconButton from '@mui/material/IconButton';
import Container from '@mui/material/Container';
import MenuIcon from '@mui/icons-material/Menu';
import ChevronLeftIcon from '@mui/icons-material/ChevronLeft';
import AccountIcon from '@mui/icons-material/AccountCircle';
import SearchIcon from '@mui/icons-material/Search';
import {
  alpha,
  Button,
  CssBaseline,
  PaletteMode,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import {DarkMode, LightMode, Monitor} from '@mui/icons-material';
import {lightGreen, red, yellow, grey} from '@mui/material/colors';
import * as Sentry from '@sentry/react';

import AuditGroup from './pages/groups/Audit';
import AuditRole from './pages/roles/Audit';
import AuditUser from './pages/users/Audit';
import ExpiringGroups from './pages/groups/Expiring';
import ExpiringRoles from './pages/roles/Expiring';
import Home from './pages/Home';
import ListApps from './pages/apps/List';
import ListAppRequests from './pages/app_requests/List';
import ListDeletionRequests from './pages/deletion_requests/List';
import ListGroups from './pages/groups/List';
import ListGroupRequests from './pages/group_requests/List';
import ListRequests from './pages/requests/List';
import ListRoles from './pages/roles/List';
import ListRoleRequests from './pages/role_requests/List';
import ListServicePrincipals from './pages/service_principals/List';
import ListTags from './pages/tags/List';
import ListUsers from './pages/users/List';
import NavItems from './components/NavItems';
import QuickSwitcher from './components/QuickSwitcher';
import {TABLE_SEARCH_WIDTH, TABLE_TOP_BAR_PADDING_X} from './components/TableTopBar';
import NotFound from './pages/NotFound';
import ReadApp from './pages/apps/Read';
import ReadAppRequest from './pages/app_requests/Read';
import ReadDeletionRequest from './pages/deletion_requests/Read';
import ReadGroup from './pages/groups/Read';
import ReadGroupRequest from './pages/group_requests/Read';
import ReadServicePrincipal from './pages/service_principals/Read';
import ReadTag from './pages/tags/Read';
import ReadUser from './pages/users/Read';
import {useCurrentUser} from './authentication';
import ReadRequest from './pages/requests/Read';
import ReadRoleRequest from './pages/role_requests/Read';
import ConfettiToggleButton from './components/confetti/ConfettiToggleButton';
import {ConfettiProvider, useConfetti} from './components/confetti/ConfettiContext';

import {appName} from './config/accessConfig';

const drawerWidth: number = 240;

// Touch screens, where a finger rather than a mouse picks what to press.
const COARSE_POINTER = '@media (pointer: coarse)';

const isMacPlatform =
  typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/.test(navigator.platform ?? navigator.userAgent);

interface AppBarProps extends MuiAppBarProps {
  open?: boolean;
}

const AppBar = styled(MuiAppBar, {
  shouldForwardProp: (prop) => prop !== 'open',
})<AppBarProps>(({theme, open}) => ({
  zIndex: theme.zIndex.drawer + 1,
  transition: theme.transitions.create(['width', 'margin'], {
    easing: theme.transitions.easing.sharp,
    duration: theme.transitions.duration.leavingScreen,
  }),
  ...(open && {
    marginLeft: drawerWidth,
    width: `calc(100% - ${drawerWidth}px)`,
    transition: theme.transitions.create(['width', 'margin'], {
      easing: theme.transitions.easing.sharp,
      duration: theme.transitions.duration.enteringScreen,
    }),
  }),
}));

const Drawer = styled(MuiDrawer, {
  shouldForwardProp: (prop) => prop !== 'open',
})(({theme, open}) => ({
  '& .MuiDrawer-paper': {
    position: 'relative',
    whiteSpace: 'nowrap',
    width: drawerWidth,
    transition: theme.transitions.create('width', {
      easing: theme.transitions.easing.sharp,
      duration: theme.transitions.duration.enteringScreen,
    }),
    boxSizing: 'border-box',
    ...(!open && {
      overflowX: 'hidden',
      transition: theme.transitions.create('width', {
        easing: theme.transitions.easing.sharp,
        duration: theme.transitions.duration.leavingScreen,
      }),
      width: theme.spacing(7),
      [theme.breakpoints.up('sm')]: {
        width: theme.spacing(9),
      },
    }),
  },
}));

function ThemeToggle({setThemeMode, condensed}: {setThemeMode: (theme: PaletteMode) => void; condensed: boolean}) {
  const [storedTheme, setStoredTheme] = React.useState(
    localStorage.getItem('user-set-color-scheme') as 'light' | 'dark' | null,
  );
  const currentTheme = useTheme();
  const systemTheme = useMediaQuery('(prefers-color-scheme: dark)') ? 'dark' : 'light';
  const {registerThemeToggleClick} = useConfetti();

  const handleThemeOverride = (theme: PaletteMode) => {
    registerThemeToggleClick();
    setThemeMode(theme);
    localStorage.setItem('user-set-color-scheme', theme);
    setStoredTheme(theme);
  };

  const handleSystemDefault = () => {
    registerThemeToggleClick();
    setThemeMode(systemTheme);
    localStorage.removeItem('user-set-color-scheme');
    setStoredTheme(null);
  };

  return (
    <ToggleButtonGroup size="small">
      {(currentTheme.palette.mode != 'light' || !condensed) && (
        <Tooltip title="Light Mode">
          <ToggleButton
            value="left"
            selected={storedTheme === 'light'}
            onClick={() => handleThemeOverride('light')}
            aria-label="Light mode">
            <LightMode />
          </ToggleButton>
        </Tooltip>
      )}
      {!condensed && (
        <Tooltip title="System Default">
          <ToggleButton
            value="center"
            selected={storedTheme == null}
            onClick={handleSystemDefault}
            aria-label="System Default">
            <Monitor />
          </ToggleButton>
        </Tooltip>
      )}
      {(currentTheme.palette.mode != 'dark' || !condensed) && (
        <Tooltip title="Dark Mode">
          <ToggleButton
            value="right"
            selected={storedTheme === 'dark'}
            onClick={() => handleThemeOverride('dark')}
            aria-label="Dark mode">
            <DarkMode />
          </ToggleButton>
        </Tooltip>
      )}
    </ToggleButtonGroup>
  );
}

function DrawerContents({
  open,
  onToggle,
  setThemeMode,
  temporary = false,
}: {
  open: boolean;
  onToggle: () => void;
  setThemeMode: (theme: PaletteMode) => void;
  temporary?: boolean;
}) {
  return (
    <>
      <Toolbar
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-end',
          px: [1],
        }}>
        <Link
          to="/"
          component={RouterLink}
          sx={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-start',
            px: 2,
            textDecoration: 'none',
          }}>
          <Avatar src="/logo-square.png" variant="square" />
          <Typography
            title={appName}
            component="h1"
            variant="h5"
            noWrap
            sx={{
              color: 'text.accent',
              px: 2,
              maxWidth: 125,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}>
            {appName.toUpperCase()}
          </Typography>
        </Link>
        <IconButton onClick={onToggle} aria-label="close drawer">
          <ChevronLeftIcon />
        </IconButton>
      </Toolbar>
      <Divider />
      <List component="nav">
        <NavItems open={open} togglingSections={temporary} />
      </List>
      <Stack
        direction={open ? 'row' : 'column'}
        spacing={1}
        sx={{
          marginTop: 'auto',
          p: 2,
          alignItems: 'center',
        }}>
        <ThemeToggle setThemeMode={setThemeMode} condensed={!open} />
        <ConfettiToggleButton />
      </Stack>
    </>
  );
}

function Dashboard({setThemeMode}: {setThemeMode: (theme: PaletteMode) => void}) {
  const theme = useTheme();
  // Below `md` the navigation is a temporary drawer over the page, closed
  // until opened from the app bar. Read synchronously so phones never render
  // the permanent drawer first.
  const compact = useMediaQuery(theme.breakpoints.down('md'), {noSsr: true});
  const [open, setOpen] = React.useState(true);
  const [mobileOpen, setMobileOpen] = React.useState(false);
  // Every navigation closes the phone drawer, including a tap on the page
  // already open, which changes the location's key but not its path. Closed
  // while rendering the new location, so the drawer never paints over it.
  const location = useLocation();
  const [drawerLocationKey, setDrawerLocationKey] = React.useState(location.key);
  if (drawerLocationKey !== location.key) {
    setDrawerLocationKey(location.key);
    setMobileOpen(false);
  }
  const [quickSwitcherOpen, setQuickSwitcherOpen] = React.useState(false);
  const toggleDrawer = () => {
    if (compact) {
      setMobileOpen(!mobileOpen);
    } else {
      setOpen(!open);
    }
  };
  const drawerOpen = compact ? mobileOpen : open;

  // Global cmd/ctrl+K opens the quick switcher from anywhere in the app.
  React.useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      // Only claim the platform-native palette chord (⌘K on macOS, Ctrl+K
      // elsewhere) so we don't clobber macOS's Ctrl+K "delete to end of line"
      // in text fields. `event.key` can be undefined for some synthetic/IME
      // keydowns, hence the optional chaining.
      const modifierPressed = isMacPlatform ? event.metaKey : event.ctrlKey;
      if (modifierPressed && event.key?.toLowerCase() === 'k') {
        event.preventDefault();
        setQuickSwitcherOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  return (
    <Box sx={{display: 'flex', minWidth: '20rem', overflowX: 'hidden'}}>
      {/* Above the permanent drawer, but under the temporary one and its backdrop. */}
      <AppBar position="absolute" open={!compact && open} sx={compact ? {zIndex: 'appBar'} : undefined}>
        <Toolbar
          sx={{
            pr: {xs: 1, sm: '24px'}, // keep right padding when drawer closed
          }}>
          <IconButton
            edge="start"
            color="inherit"
            aria-label="open drawer"
            onClick={toggleDrawer}
            sx={{
              marginRight: {xs: 1, sm: '36px'},
              ...(drawerOpen && {display: 'none'}),
            }}>
            <MenuIcon />
          </IconButton>
          <Box sx={{flexGrow: 1}} />
          <Box
            sx={(theme) => ({
              display: 'flex',
              alignItems: 'center',
              width: {xs: 'auto', sm: `calc(${TABLE_SEARCH_WIDTH}px + ${theme.spacing(TABLE_TOP_BAR_PADDING_X)})`},
            })}>
            <Tooltip title="Search (users, groups, roles, apps)">
              <IconButton
                color="inherit"
                aria-label="Search"
                onClick={() => setQuickSwitcherOpen(true)}
                sx={{display: {xs: 'inline-flex', sm: 'none'}, width: 44, height: 44}}>
                <SearchIcon />
              </IconButton>
            </Tooltip>
            <Tooltip title="Search (users, groups, roles, apps)">
              <Button
                color="inherit"
                onClick={() => setQuickSwitcherOpen(true)}
                startIcon={<SearchIcon />}
                sx={{
                  display: {xs: 'none', sm: 'inline-flex'},
                  flexGrow: 1,
                  mr: 1,
                  textTransform: 'none',
                  borderColor: alpha('#fff', 0.4),
                  color: 'inherit',
                }}
                variant="outlined"
                size="small">
                Search
                <Box
                  component="span"
                  sx={{
                    ml: 'auto',
                    px: 0.75,
                    py: 0.1,
                    borderRadius: 1,
                    fontSize: '0.7rem',
                    lineHeight: 1.6,
                    backgroundColor: alpha('#fff', 0.15),
                    // No keyboard shortcut to advertise on a touch screen.
                    '@media (pointer: coarse)': {display: 'none'},
                  }}>
                  {isMacPlatform ? '⌘K' : 'Ctrl K'}
                </Box>
              </Button>
            </Tooltip>
            <IconButton color="inherit" component={RouterLink} to="/users/@me" aria-label="My profile">
              <AccountIcon />
            </IconButton>
          </Box>
        </Toolbar>
      </AppBar>
      <QuickSwitcher open={quickSwitcherOpen} onClose={() => setQuickSwitcherOpen(false)} />
      {compact ? (
        <MuiDrawer
          variant="temporary"
          open={mobileOpen}
          onClose={() => setMobileOpen(false)}
          ModalProps={{keepMounted: true}}
          sx={{'& .MuiDrawer-paper': {width: drawerWidth, boxSizing: 'border-box'}}}>
          <DrawerContents open temporary onToggle={toggleDrawer} setThemeMode={setThemeMode} />
        </MuiDrawer>
      ) : (
        <Drawer variant="permanent" open={open}>
          <DrawerContents open={open} onToggle={toggleDrawer} setThemeMode={setThemeMode} />
        </Drawer>
      )}
      <Box
        component="main"
        sx={{
          backgroundColor: (theme) =>
            theme.palette.mode === 'light' ? theme.palette.grey[200] : theme.palette.grey[800],
          flexGrow: 1,
          minWidth: 0,
          // The dynamic viewport height excludes browser toolbars that `vh`
          // counts, which would otherwise hide the bottom of the page on phones.
          height: '100vh',
          '@supports (height: 100dvh)': {height: '100dvh'},
          overflow: 'auto',
        }}>
        <Toolbar />
        <Container
          maxWidth="xl"
          sx={(theme) => ({
            mt: {xs: 2, sm: 4},
            mb: 4,
            px: {xs: 1, sm: 3},
            // Pages nest their own container; on phones this one's gutter is enough.
            [theme.breakpoints.down('sm')]: {'& .MuiContainer-root': {px: 0, mt: 0}},
          })}>
          <Routes>
            <Route path="/" element={<Home />} />
            <Route path="/users" element={<ListUsers />} />
            <Route path="/users/:id" element={<ReadUser />} />
            <Route path="/users/:id/audit" element={<AuditUser />} />
            <Route path="/groups" element={<ListGroups />} />
            <Route path="/groups/:id" element={<ReadGroup />} />
            <Route path="/groups/:id/audit" element={<AuditGroup />} />
            <Route path="/roles" element={<ListRoles />} />
            <Route path="/roles/:id" element={<ReadGroup />} />
            <Route path="/roles/:id/audit" element={<AuditRole />} />
            <Route path="/apps" element={<ListApps />} />
            <Route path="/apps/:id" element={<ReadApp />} />
            <Route path="/requests" element={<ListRequests />} />
            <Route path="/requests/:id" element={<ReadRequest />} />
            <Route path="/expiring-groups" element={<ExpiringGroups />} />
            <Route path="/expiring-roles" element={<ExpiringRoles />} />
            <Route path="/tags" element={<ListTags />} />
            <Route path="/tags/:id" element={<ReadTag />} />
            <Route path="/service-principals" element={<ListServicePrincipals />} />
            <Route path="/service-principals/:id" element={<ReadServicePrincipal />} />
            <Route path="/role-requests" element={<ListRoleRequests />} />
            <Route path="/role-requests/:id" element={<ReadRoleRequest />} />
            <Route path="/group-requests" element={<ListGroupRequests />} />
            <Route path="/group-requests/:id" element={<ReadGroupRequest />} />
            <Route path="/app-requests" element={<ListAppRequests />} />
            <Route path="/app-requests/:id" element={<ReadAppRequest />} />
            <Route path="/deletion-requests" element={<ListDeletionRequests />} />
            <Route path="/deletion-requests/:id" element={<ReadDeletionRequest />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </Container>
      </Box>
    </Box>
  );
}

interface AppStateProps {
  source: string | undefined;
  theme: Theme;
  setMode: (mode: PaletteMode) => void;
}

export default function App() {
  const storedTheme = localStorage.getItem('user-set-color-scheme') as 'light' | 'dark' | null;
  const systemTheme = useMediaQuery('(prefers-color-scheme: dark)') ? 'dark' : 'light';
  const initialMode = storedTheme ?? systemTheme;
  const [mode, setMode] = React.useState<PaletteMode>(initialMode);
  const [searchParams] = useSearchParams();
  const source = searchParams.get('source') ?? undefined;

  // See https://discord.com/branding
  const theme = React.useMemo(() => {
    const base = createTheme({
      palette: {
        mode,
        primary: {
          main: '#5865F2',
          light: '#A5B2FF',
          dark: '#5C6299',
        },
        secondary: {
          main: '#EB459E',
        },
        error: {
          main: '#ED4245',
        },
        warning: {
          main: '#FEE75C',
        },
        info: {
          main: '#4287f5',
        },
        success: {
          main: '#57F287',
        },
        text: {
          accent: mode === 'light' ? '#5865F2' : '#A5B2FF',
        },
      },
      components: {
        // Dialogs fill the screen on phones, where a centred dialog leaves too
        // little room for its form. Date pickers keep their own small dialog.
        MuiDialog: {
          styleOverrides: {
            paper: ({theme}) => ({
              [theme.breakpoints.down('sm')]: {
                '&:not(:has(.MuiPickersLayout-root))': {
                  margin: 0,
                  width: '100%',
                  maxWidth: '100%',
                  height: '100%',
                  maxHeight: '100%',
                  borderRadius: 0,
                  // A form inside fills the dialog too, so its actions sit at the bottom.
                  '& > form': {display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0},
                },
              },
            }),
          },
        },
        // A finger needs a bigger target than a mouse pointer: on touch screens controls are at least
        // 44px, and rows show when they are pressed.
        MuiIconButton: {
          styleOverrides: {
            root: {[COARSE_POINTER]: {minWidth: 44, minHeight: 44}},
          },
        },
        MuiButton: {
          styleOverrides: {
            root: {[COARSE_POINTER]: {minHeight: 44}},
          },
        },
        MuiToggleButton: {
          styleOverrides: {
            root: {[COARSE_POINTER]: {minHeight: 44}},
          },
        },
        MuiListItemButton: {
          styleOverrides: {
            root: ({theme}) => ({
              [COARSE_POINTER]: {
                minHeight: 44,
                '&:active': {backgroundColor: theme.palette.action.selected},
              },
            }),
          },
        },
        // The Autocomplete's clear and open buttons keep their size: the field leaves room for them
        // as they are, so grown they would cover the typed text, and the field is the target a finger
        // finds.
        MuiAutocomplete: {
          styleOverrides: {
            clearIndicator: {[COARSE_POINTER]: {minWidth: 'auto', minHeight: 'auto'}},
            popupIndicator: {[COARSE_POINTER]: {minWidth: 'auto', minHeight: 'auto'}},
          },
        },
        // MUI 9 defaults this to 36px; 56px keeps the nav labels in one column clear of their icons.
        MuiListItemIcon: {
          styleOverrides: {
            root: {minWidth: 56},
          },
        },
        MuiChip: {
          styleOverrides: {
            colorPrimary: ({ownerState, theme}) => ({
              ...(ownerState.variant === 'outlined' &&
                ownerState.color === 'primary' && {
                  color: theme.palette.text.accent,
                  borderColor: theme.palette.text.accent,
                }),
            }),
            deleteIcon: ({ownerState, theme}) => ({
              ...(ownerState.variant === 'outlined' &&
                ownerState.color === 'primary' && {
                  color: theme.palette.text.accent,
                }),
            }),
          },
        },
      },
    });
    return createTheme(base, {
      palette: {
        highlight: {
          success: base.palette.augmentColor({
            color: {main: mode === 'light' ? lightGreen[100] : alpha(lightGreen[500], 0.3)},
            name: 'success',
          }),
          warning: base.palette.augmentColor({
            color: {
              main: mode === 'light' ? yellow[100] : alpha(yellow[500], 0.3),
              // using this as a general contrast color but MUI doesn't have that field built in
              contrastText: mode === 'light' ? alpha(yellow[300], 0.8) : alpha(yellow[200], 0.3),
            },
            name: 'warning',
          }),
          danger: base.palette.augmentColor({
            color: {
              main: mode === 'light' ? red[100] : alpha(red[500], 0.3),
              // using this as a general contrast color but MUI doesn't have that field built in
              contrastText: mode === 'light' ? alpha(red[200], 0.7) : alpha(red[300], 0.3),
            },
            name: 'danger',
          }),
          info: base.palette.augmentColor({
            color: {
              main: mode === 'light' ? grey[100] : alpha(grey[700], 0.3),
              // using this as a general contrast color but MUI doesn't have that field built in
              contrastText: mode === 'light' ? alpha(grey[300], 0.8) : alpha(grey[200], 0.3),
            },
            name: 'info',
          }),
        },
      },
    });
  }, [mode]);

  const updateMode = React.useCallback(
    (mode: PaletteMode) => {
      setMode(mode);
      localStorage.setItem('user-set-color-scheme', mode);
    },
    [setMode],
  );

  return <AppState source={source} theme={theme} setMode={updateMode} />;
}

function AppState({source, theme, setMode}: AppStateProps) {
  useCurrentUser();

  React.useEffect(() => {
    if (source) {
      Sentry.addBreadcrumb({
        category: 'navigation',
        message: `Access navigation from source referrer`,
        data: {source},
        level: 'info',
      });
      Sentry.setTag('source', source);
    }
  }, [source]);

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <ConfettiProvider>
        <Dashboard setThemeMode={setMode} />
      </ConfettiProvider>
    </ThemeProvider>
  );
}
