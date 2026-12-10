import * as React from 'react';
import {flushSync} from 'react-dom';
import {Link as RouterLink} from 'react-router-dom';

import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import Link from '@mui/material/Link';
import Paper from '@mui/material/Paper';
import Stack from '@mui/material/Stack';
import Typography from '@mui/material/Typography';
import AppIcon from '@mui/icons-material/AppShortcut';
import GroupIcon from '@mui/icons-material/People';

import {AppGroupDetail, AppTagMapDetail, OktaGroupTagMapDetail, TagDetail} from '../../api/apiSchemas';
import {ConstraintHelpRegion} from '../../components/ConstraintHelp';
import MarkdownDescription from '../../components/MarkdownDescription';
import {AccessRow, AccessRowList} from '../../components/rows/AccessRow';
import {OpenPageLink, RowDescription} from '../../components/rows/DetailRows';
import {EmptyRows} from '../../components/rows/EmptyRows';
import {InlineConfirm} from '../../components/rows/InlineConfirm';
import {RowBadge} from '../../components/rows/RowChips';
import {displayGroupType} from '../../helpers';
import {constraintDetail, constraintLabel, constraintSummary} from '../../constraintCopy';
import {constraintValue} from './TagConstraintList';

// A tag's constraints as rows: the constraint and its value, what it does, and its longer help when expanded.
export function TagConstraintRows({
  constraintKeys,
  constraints,
  propagateToRoles,
}: {
  constraintKeys: string[];
  constraints: Record<string, number | boolean>;
  propagateToRoles: boolean;
}) {
  const helpId = React.useId();
  return (
    <AccessRowList aria-label="constraints">
      {constraintKeys.map((key) => {
        const paragraphs = constraintDetail(key, propagateToRoles);
        return (
          <AccessRow
            key={key}
            primary={constraintLabel(key)}
            badge={<RowBadge label={constraintValue(key, constraints[key])} />}
            secondary={constraintSummary(key, propagateToRoles)}>
            {paragraphs.length > 0 ? (
              <ConstraintHelpRegion sections={[{paragraphs}]} expanded regionId={`${helpId}-${key}`} />
            ) : null}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}

interface RemoveTagProps {
  message: React.ReactNode;
  // Resolves once the tag is removed, or rejects with why it could not be.
  onConfirm: () => Promise<unknown>;
}

// What an expanded row says about how it carries the tag, with a Remove tag button that asks first.
function TagPathLine({children, remove}: {children: React.ReactNode; remove?: RemoveTagProps | null}) {
  const [confirming, setConfirming] = React.useState(false);
  const removeButton = React.useRef<HTMLButtonElement>(null);
  return (
    <Box sx={{mt: 1}}>
      <Stack direction="row" sx={{gap: 1, alignItems: 'center'}}>
        <Box sx={{flex: 1, minWidth: 0}}>{children}</Box>
        {remove != null && !confirming && (
          <Button
            ref={removeButton}
            size="small"
            color="error"
            variant="contained"
            disableElevation
            onClick={() => setConfirming(true)}>
            Remove tag
          </Button>
        )}
      </Stack>
      {remove != null && confirming && (
        <Paper variant="outlined" sx={{p: 1.5, mt: 1}}>
          <InlineConfirm
            message={remove.message}
            confirmLabel="Remove tag"
            onConfirm={remove.onConfirm}
            onCancel={() => {
              // Remove tag comes back in place of the question; focus it so the keyboard doesn't land on the page.
              flushSync(() => setConfirming(false));
              removeButton.current?.focus();
            }}
          />
        </Paper>
      )}
    </Box>
  );
}

interface TaggedRowsProps<T> {
  tag: TagDetail;
  items: T[];
  // Whether the person may take the tag off; only admins can, as on the desktop tables.
  canRemove: boolean;
  // Resolves once the tag is removed, or rejects with why it could not be.
  onRemove: (item: T) => Promise<unknown>;
}

export function TaggedAppRows({tag, items, canRemove, onRemove}: TaggedRowsProps<AppTagMapDetail>) {
  if (items.length === 0) {
    return <EmptyRows />;
  }
  return (
    <AccessRowList aria-label="apps with tag">
      {items.map((tagMap) => {
        const app = tagMap.active_app;
        return (
          <AccessRow
            key={app?.id}
            primary={app?.name}
            badge={<RowBadge label="App" />}
            // Clamped to a line, as on the apps list.
            secondary={app?.description ? <MarkdownDescription description={app.description} inline /> : undefined}>
            <TagPathLine
              remove={
                canRemove
                  ? {
                      message: (
                        <>
                          Remove tag <b>{tag.name}</b> from <b>{app?.name}</b>?
                        </>
                      ),
                      onConfirm: () => onRemove(tagMap),
                    }
                  : null
              }>
              <Typography variant="body2" sx={{color: 'text.secondary'}}>
                The app&apos;s groups carry the tag through the app.
              </Typography>
            </TagPathLine>
            {app != null && (
              <OpenPageLink to={`/apps/${app.name}`} icon={<AppIcon />}>
                Open {app.name}
              </OpenPageLink>
            )}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}

export function TaggedGroupRows({tag, items, canRemove, onRemove}: TaggedRowsProps<OktaGroupTagMapDetail>) {
  if (items.length === 0) {
    return <EmptyRows />;
  }
  return (
    <AccessRowList aria-label="groups with tag">
      {items.map((tagMap) => {
        const group = tagMap.active_group;
        // An app group carries its app's tags, which come off only with the app's; as on the desktop table,
        // the mapping says which way the group has the tag.
        const viaApp = tagMap.active_app_tag_mapping != null;
        const appName = viaApp ? (group as unknown as AppGroupDetail | undefined)?.app?.name : undefined;
        const source = viaApp ? (
          <Chip label={appName ?? 'App'} color="primary" variant="outlined" size="small" />
        ) : (
          <Chip label="Direct" color="primary" size="small" />
        );
        return (
          <AccessRow
            key={(group?.id ?? '') + (viaApp ? 'app' : 'direct')}
            primary={group?.name}
            badge={group?.type != 'okta_group' ? <RowBadge label={displayGroupType(group)} /> : undefined}
            secondary={
              <>
                {source}
                <span>{viaApp ? '· through its app' : '· tagged directly'}</span>
              </>
            }>
            <RowDescription description={group?.description} />
            <TagPathLine
              remove={
                canRemove && !viaApp
                  ? {
                      message: (
                        <>
                          Remove tag <b>{tag.name}</b> from <b>{group?.name}</b>?
                        </>
                      ),
                      onConfirm: () => onRemove(tagMap),
                    }
                  : null
              }>
              <Stack direction="row" sx={{gap: 1, alignItems: 'center', flexWrap: 'wrap'}}>
                {source}
                <Typography variant="caption" sx={{color: 'text.secondary'}}>
                  {viaApp ? 'Tagged through its app' : 'Tagged directly'}
                </Typography>
              </Stack>
              {viaApp && (
                <Typography variant="body2" sx={{color: 'text.secondary', mt: 0.5}}>
                  {appName != null ? (
                    <>
                      To remove it, remove the tag from the app{' '}
                      <Link component={RouterLink} to={`/apps/${appName}`} sx={{color: 'text.accent'}}>
                        {appName}
                      </Link>
                      .
                    </>
                  ) : (
                    'To remove it, remove the tag from its app.'
                  )}
                </Typography>
              )}
            </TagPathLine>
            {group != null && (
              <OpenPageLink to={`/groups/${group.name}`} icon={<GroupIcon />}>
                Open {group.name}
              </OpenPageLink>
            )}
          </AccessRow>
        );
      })}
    </AccessRowList>
  );
}
