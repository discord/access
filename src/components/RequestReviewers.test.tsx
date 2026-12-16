import {afterEach, beforeEach, describe, it, expect, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';

// Wide unless a test says the screen is narrow.
const screenSize = vi.hoisted(() => ({narrow: false}));
vi.mock('@mui/material/useMediaQuery', () => ({default: () => screenSize.narrow}));

import RequestReviewers from './RequestReviewers';
import {ACCESS_APP_RESERVED_NAME} from '../authorization';
import {OktaUserSummary, RequestReviewers as RequestReviewersData} from '../api/apiSchemas';

const user = (id: string, first: string): OktaUserSummary => ({
  id,
  email: `${first.toLowerCase()}@example.com`,
  first_name: first,
  last_name: 'Tester',
  display_name: null,
});

const LEVELS: RequestReviewersData['reviewers_by_level'] = [
  {owner_level: 'group_owners', reviewers: [user('u2', 'Zed'), user('u1', 'Amy')]},
  {owner_level: 'app_owners', reviewers: [user('u4', 'Bea')]},
  {owner_level: 'access_admins', reviewers: [user('u3', 'Root')]},
];

const renderPanel = (reviewers: RequestReviewersData | undefined) =>
  render(
    <MemoryRouter>
      <RequestReviewers reviewers={reviewers} groupName="App-Foo-Admin" appName="Foo" />
    </MemoryRouter>,
  );

describe('RequestReviewers', () => {
  it('renders nothing while the reviewers are loading', () => {
    const {container} = renderPanel(undefined);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders one titled table per owner level, in order', () => {
    renderPanel({reviewers_by_level: LEVELS});
    const tables = screen.getAllByRole('table');
    expect(tables.map((t) => t.getAttribute('aria-label'))).toEqual(['group_owners', 'app_owners', 'access_admins']);
    expect(within(tables[0]).getByText('App-Foo-Admin Owners')).toBeTruthy();
    expect(within(tables[1]).getByText('Foo App Owners')).toBeTruthy();
    expect(within(tables[2]).getByText(`${ACCESS_APP_RESERVED_NAME} Admins`)).toBeTruthy();
  });

  it('marks only the first level as assigned and sorts reviewers by name', () => {
    renderPanel({reviewers_by_level: LEVELS});
    const tables = screen.getAllByRole('table');
    expect(within(tables[0]).getByText('Assigned')).toBeTruthy();
    expect(within(tables[1]).queryByText('Assigned')).toBeNull();
    expect(within(tables[2]).queryByText('Assigned')).toBeNull();
    const names = within(tables[0])
      .getAllByRole('link')
      .filter((link) => link.textContent?.includes('Tester'))
      .map((link) => link.textContent);
    expect(names).toEqual(['Amy Tester', 'Zed Tester']);
  });

  it('warns when no one is eligible', () => {
    renderPanel({reviewers_by_level: []});
    expect(screen.queryAllByRole('table')).toHaveLength(0);
    expect(screen.getByText('No one is currently eligible to review this request.')).toBeTruthy();
    expect(screen.queryByText('Assigned')).toBeNull();
    expect(screen.queryByText(/assigned to/)).toBeNull();
  });

  it('does not warn when someone is eligible', () => {
    renderPanel({reviewers_by_level: LEVELS});
    expect(screen.queryByText('No one is currently eligible to review this request.')).toBeNull();
  });

  it('says the request is assigned to the reviewers below when one level has reviewers', () => {
    renderPanel({reviewers_by_level: [LEVELS[2]]});
    expect(screen.getByText(/assigned to the reviewers below/)).toBeTruthy();
    expect(screen.queryByText(/escalate/)).toBeNull();
  });

  it('lists the other reviewers for escalation when more than one level has reviewers', () => {
    renderPanel({reviewers_by_level: LEVELS});
    expect(screen.getByText(/assigned to the first group of reviewers below/)).toBeTruthy();
    expect(screen.getByText(/listed in order if you need to escalate/)).toBeTruthy();
  });
});

describe('RequestReviewers on a narrow screen', () => {
  beforeEach(() => {
    screenSize.narrow = true;
  });
  afterEach(() => {
    screenSize.narrow = false;
  });

  it('renders nothing while the reviewers are loading', () => {
    const {container} = renderPanel(undefined);
    expect(container).toBeEmptyDOMElement();
  });

  it('gives each owner level a section of rows, in order, instead of a table', () => {
    renderPanel({reviewers_by_level: LEVELS});
    expect(screen.queryAllByRole('table')).toHaveLength(0);
    const sections = screen.getAllByRole('region');
    expect(sections.map((section) => section.getAttribute('aria-label'))).toEqual([
      'App-Foo-Admin Owners',
      'Foo App Owners',
      `${ACCESS_APP_RESERVED_NAME} Admins`,
    ]);
    expect(within(sections[0]).getByRole('heading')).toHaveTextContent('App-Foo-Admin Owners · 2');
  });

  it('marks only the first level as assigned', () => {
    renderPanel({reviewers_by_level: LEVELS});
    const sections = screen.getAllByRole('region');
    expect(within(sections[0]).getByText('Assigned')).toBeInTheDocument();
    expect(within(sections[1]).queryByText('Assigned')).toBeNull();
    expect(within(sections[2]).queryByText('Assigned')).toBeNull();
  });

  it("lists a level's reviewers by name, each row linking to the person with their email", () => {
    renderPanel({reviewers_by_level: LEVELS});
    const rows = within(screen.getByRole('list', {name: 'App-Foo-Admin Owners'})).getAllByRole('link');
    expect(rows.map((row) => row.getAttribute('href'))).toEqual(['/users/amy@example.com', '/users/zed@example.com']);
    expect(rows[0]).toHaveTextContent('Amy Tester');
    expect(rows[0]).toHaveTextContent('amy@example.com');
  });

  it('keeps the note on who the request is assigned to', () => {
    renderPanel({reviewers_by_level: LEVELS});
    expect(screen.getByText(/assigned to the first group of reviewers below/)).toBeInTheDocument();
  });

  it('warns when no one is eligible, with no sections', () => {
    renderPanel({reviewers_by_level: []});
    expect(screen.getByText('No one is currently eligible to review this request.')).toBeInTheDocument();
    expect(screen.queryAllByRole('region')).toHaveLength(0);
    expect(screen.queryByText('Assigned')).toBeNull();
  });
});
