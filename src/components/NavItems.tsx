import * as React from 'react';
import {Link as RouterLink} from 'react-router-dom';
import Divider from '@mui/material/Divider';
import List from '@mui/material/List';
import ListItem, {ListItemProps} from '@mui/material/ListItem';
import ListItemButton from '@mui/material/ListItemButton';
import Collapse from '@mui/material/Collapse';
import ListItemIcon from '@mui/material/ListItemIcon';
import ListItemText from '@mui/material/ListItemText';
import ListSubheader from '@mui/material/ListSubheader';
import Tooltip from '@mui/material/Tooltip';
import ExpandLess from '@mui/icons-material/ExpandLess';
import ExpandMore from '@mui/icons-material/ExpandMore';
import UserIcon from '@mui/icons-material/Person';
import GroupIcon from '@mui/icons-material/People';
import RoleIcon from '@mui/icons-material/Diversity3';
import AppIcon from '@mui/icons-material/AppShortcut';
import AccessRequestIcon from './icons/MoreTime';
import RequestFromMe from '@mui/icons-material/AssignmentInd';
import RequestToMe from '@mui/icons-material/AssignmentReturn';
import RequestAll from '@mui/icons-material/Assignment';
import ExpiringGroupsIcon from '@mui/icons-material/RunningWithErrors';
import ExpiringMyAccess from '@mui/icons-material/AccountBox';
import ExpiringOwnedByMe from '@mui/icons-material/AccountTree';
import ExpiringRolesOwnedByMe from '@mui/icons-material/HowToReg';
import ExpiringAll from '@mui/icons-material/SwitchAccount';
import GroupRequestIcon from '@mui/icons-material/GroupAdd';
import AppRequestIcon from '@mui/icons-material/AddBox';
import DeletionRequestIcon from '@mui/icons-material/DeleteSweep';
import ServicePrincipalIcon from '@mui/icons-material/SmartToy';

import {useCurrentUser} from '../authentication';
import {isAccessAdmin} from '../authorization';

interface ListItemLinkProps extends ListItemProps {
  // Leave out to make the item only open and close its section.
  to?: string;
  displayText: string;
  displayIcon?: React.JSX.Element;
  open?: boolean;
  tooltip?: string;
}

function ListItemLink(props: ListItemLinkProps) {
  const {to, displayText, displayIcon, open, tooltip, ...other} = props;

  let icon = null;
  if (open != null) {
    icon = open ? <ExpandLess /> : <ExpandMore />;
  }

  other.sx = Object.assign({textDecoration: 'none', color: 'inherit', p: 0}, other.sx ?? {});

  const button = (
    <ListItemButton aria-expanded={to == null ? open : undefined}>
      <ListItemIcon>{displayIcon}</ListItemIcon>
      <ListItemText primary={displayText} />
      {icon}
    </ListItemButton>
  );

  const linkProps = to == null ? {} : {component: RouterLink, to};
  return (
    <ListItem {...linkProps} {...other}>
      {tooltip ? (
        <Tooltip title={tooltip} placement="right" enterDelay={400}>
          {button}
        </Tooltip>
      ) : (
        button
      )}
    </ListItem>
  );
}

const subheaderSx = {
  pl: 4,
  lineHeight: '2rem',
  fontSize: '0.7rem',
  fontWeight: 600,
  letterSpacing: '0.08em',
  textTransform: 'uppercase',
  color: 'text.secondary',
};

interface NavItemsProps {
  open: boolean;
  // Section headings only open and close their sections, for a drawer that closes on navigation.
  // Each section ends with an "All" item linking where the heading would.
  togglingSections?: boolean;
}

// Integration MUI Link with React Router Link
// https://mui.com/material-ui/guides/routing/#link
export default function NavItems(props: NavItemsProps) {
  const [openAccessRequests, setOpenAccessRequests] = React.useState(false);
  const [openGroupRequests, setOpenGroupRequests] = React.useState(false);
  const [openAppRequests, setOpenAppRequests] = React.useState(false);
  const [openDeletionRequests, setOpenDeletionRequests] = React.useState(false);
  const [openExpiringAccess, setOpenExpiringAccess] = React.useState(false);
  const currentUser = useCurrentUser();
  const sectionLink = (to: string) => (props.togglingSections ? undefined : to);

  return (
    <List>
      <ListItemLink
        to="/users"
        displayText="Users"
        displayIcon={<UserIcon />}
        tooltip="View users in your organization"
      />
      <ListItemLink
        to="/groups"
        displayText="Groups"
        displayIcon={<GroupIcon />}
        tooltip="View and manage all kinds of groups, including roles and app groups"
      />
      <ListItemLink to="/roles" displayText="Roles" displayIcon={<RoleIcon />} tooltip="View and manage roles" />
      <ListItemLink
        to="/apps"
        displayText="Apps"
        displayIcon={<AppIcon />}
        sx={{pb: 1}}
        tooltip="View and manage connected apps"
      />
      <Divider />
      <ListItemLink
        to={sectionLink('/requests')}
        displayText="Access Requests"
        displayIcon={<AccessRequestIcon />}
        open={openAccessRequests}
        onClick={() => setOpenAccessRequests(!openAccessRequests)}
        sx={{pt: 1}}
        tooltip="Create or review requests for individuals or roles to join groups"
      />
      <Collapse component="li" in={props.open && openAccessRequests} timeout="auto" unmountOnExit>
        <List disablePadding>
          <ListSubheader disableSticky sx={subheaderSx}>
            Individual
          </ListSubheader>
          <ListItemLink
            to="/requests?requester_user_id=@me"
            displayText="From Me"
            displayIcon={<RequestFromMe />}
            sx={{pl: 4}}
            tooltip="Individual access requests you submitted"
          />
          <ListItemLink
            to="/requests?assignee_user_id=@me"
            displayText="Assigned to Me"
            displayIcon={<RequestToMe />}
            sx={{pl: 4}}
            tooltip="Individual access requests assigned to you for review"
          />
          <ListItemLink
            to="/requests"
            displayText="All"
            displayIcon={<RequestAll />}
            sx={{pl: 4}}
            tooltip="All individual access requests"
          />
          <ListSubheader disableSticky sx={subheaderSx}>
            Role-Based
          </ListSubheader>
          <ListItemLink
            to="/role-requests?requester_user_id=@me"
            displayText="From Me"
            displayIcon={<RequestFromMe />}
            sx={{pl: 4}}
            tooltip="Role-based access requests you submitted"
          />
          <ListItemLink
            to="/role-requests?assignee_user_id=@me"
            displayText="Assigned to Me"
            displayIcon={<RequestToMe />}
            sx={{pl: 4}}
            tooltip="Role-based access requests assigned to you for review"
          />
          <ListItemLink
            to="/role-requests"
            displayText="All"
            displayIcon={<RequestAll />}
            sx={{pl: 4}}
            tooltip="All role-based access requests"
          />
        </List>
      </Collapse>
      <ListItemLink
        to={sectionLink('/group-requests')}
        displayText="Group Requests"
        displayIcon={<GroupRequestIcon />}
        open={openGroupRequests}
        onClick={() => setOpenGroupRequests(!openGroupRequests)}
        sx={{py: 1}}
        tooltip="Requests to create new groups, including roles and app groups"
      />
      <Collapse component="li" in={props.open && openGroupRequests} timeout="auto" unmountOnExit>
        <List disablePadding>
          <ListItemLink
            to="/group-requests?requester_user_id=@me"
            displayText="From Me"
            displayIcon={<RequestFromMe />}
            sx={{pl: 4}}
            tooltip="Group creation requests you submitted"
          />
          <ListItemLink
            to="/group-requests?assignee_user_id=@me"
            displayText="Assigned to Me"
            displayIcon={<RequestToMe />}
            sx={{pl: 4}}
            tooltip="Group creation requests assigned to you for review"
          />
          <ListItemLink
            to="/group-requests"
            displayText="All"
            displayIcon={<RequestAll />}
            sx={{pl: 4}}
            tooltip="All group creation requests"
          />
        </List>
      </Collapse>
      <ListItemLink
        to={sectionLink('/app-requests')}
        displayText="App Requests"
        displayIcon={<AppRequestIcon />}
        open={openAppRequests}
        onClick={() => setOpenAppRequests(!openAppRequests)}
        sx={{pb: 1}}
        tooltip="Requests to create new apps with their owners and initial groups"
      />
      <Collapse component="li" in={props.open && openAppRequests} timeout="auto" unmountOnExit>
        <List disablePadding>
          <ListItemLink
            to="/app-requests?requester_user_id=@me"
            displayText="From Me"
            displayIcon={<RequestFromMe />}
            sx={{pl: 4}}
            tooltip="App creation requests you submitted"
          />
          {isAccessAdmin(currentUser) && (
            <ListItemLink
              to="/app-requests?assignee_user_id=@me"
              displayText="Assigned to Me"
              displayIcon={<RequestToMe />}
              sx={{pl: 4}}
              tooltip="App creation requests awaiting your approval"
            />
          )}
          <ListItemLink
            to="/app-requests"
            displayText="All"
            displayIcon={<RequestAll />}
            sx={{pl: 4}}
            tooltip="All app creation requests"
          />
        </List>
      </Collapse>
      <ListItemLink
        to={sectionLink('/deletion-requests')}
        displayText="Deletion Requests"
        displayIcon={<DeletionRequestIcon />}
        open={openDeletionRequests}
        onClick={() => setOpenDeletionRequests(!openDeletionRequests)}
        sx={{pb: 1}}
        tooltip="Requests to delete groups and apps"
      />
      <Collapse component="li" in={props.open && openDeletionRequests} timeout="auto" unmountOnExit>
        <List disablePadding>
          <ListItemLink
            to="/deletion-requests?requester_user_id=@me"
            displayText="From Me"
            displayIcon={<RequestFromMe />}
            sx={{pl: 4}}
            tooltip="Deletion requests you submitted"
          />
          <ListItemLink
            to="/deletion-requests?assignee_user_id=@me"
            displayText="Assigned to Me"
            displayIcon={<RequestToMe />}
            sx={{pl: 4}}
            tooltip="Deletion requests assigned to you for review"
          />
          <ListItemLink
            to="/deletion-requests"
            displayText="All"
            displayIcon={<RequestAll />}
            sx={{pl: 4}}
            tooltip="All deletion requests"
          />
        </List>
      </Collapse>
      <Divider />
      <ListItemLink
        to={sectionLink('/expiring-groups')}
        displayText="Expiring Access"
        displayIcon={<ExpiringGroupsIcon />}
        open={openExpiringAccess}
        onClick={() => setOpenExpiringAccess(!openExpiringAccess)}
        sx={{pt: 1}}
        tooltip="Review access expiring soon"
      />
      <Collapse component="li" in={props.open && openExpiringAccess} timeout="auto" unmountOnExit>
        <List disablePadding>
          <ListSubheader disableSticky sx={subheaderSx}>
            Individual
          </ListSubheader>
          <ListItemLink
            to="/expiring-groups?user_id=@me"
            displayText="My Access"
            displayIcon={<ExpiringMyAccess />}
            sx={{pl: 4}}
            tooltip="Your individual access expiring soon"
          />
          <ListItemLink
            to="/expiring-groups?owner_id=@me"
            displayText="My Groups"
            displayIcon={<ExpiringOwnedByMe />}
            sx={{pl: 4}}
            tooltip="Groups you own with expiring individual access"
          />
          <ListItemLink
            to="/expiring-groups"
            displayText="All"
            displayIcon={<ExpiringAll />}
            sx={{pl: 4}}
            tooltip="All expiring individual access"
          />
          <ListSubheader disableSticky sx={subheaderSx}>
            Role-Based
          </ListSubheader>
          <ListItemLink
            to="/expiring-roles?role_owner_id=@me"
            displayText="My Roles"
            displayIcon={<ExpiringRolesOwnedByMe />}
            sx={{pl: 4}}
            tooltip="Roles you own that are losing access soon"
          />
          <ListItemLink
            to="/expiring-roles?owner_id=@me"
            displayText="My Groups"
            displayIcon={<ExpiringOwnedByMe />}
            sx={{pl: 4}}
            tooltip="Groups you own with expiring role-based access"
          />
          <ListItemLink
            to="/expiring-roles"
            displayText="All"
            displayIcon={<ExpiringAll />}
            sx={{pl: 4}}
            tooltip="All expiring role-based access"
          />
        </List>
      </Collapse>
      {isAccessAdmin(currentUser) && (
        <>
          <Divider />
          <ListItemLink
            to="/service-principals"
            displayText="Service Principals"
            displayIcon={<ServicePrincipalIcon />}
            tooltip="View and manage services that call the Access API"
          />
        </>
      )}
    </List>
  );
}
