# ContentFlow UI design system

ContentFlow uses an Inter-first system font stack with Segoe UI and system fallbacks. The browser loads no fonts or design assets from a CDN. Numeric tables use tabular figures. Main headings identify the current workspace and fieldset legends label the Quick Start steps.

| Token | Value | Use |
| --- | --- | --- |
| Primary and hover | `#0F766E`, `#115E59` | Primary actions, active navigation, links and focus |
| Accent | `#14B8A6` | Teal palette for interaction emphasis |
| Navigation | `#0F172A` | Application bar and sidebar |
| Background and surface | `#F8FAFC`, `#FFFFFF` | Workspace and panels |
| Border | `#E2E8F0` | Panel separators. Form controls use a darker boundary. |
| Text and secondary | `#0F172A`, `#475569` | Main labels and supporting text |
| Success, warning and error | `#16A34A`, `#D97706`, `#DC2626` | Color families for statuses. Type uses darker shades over light fills. |

Spacing uses 4, 8, 12, 16, 24 and 32 px steps. Buttons use an 8 px radius, panels a 12 px radius, and interactive controls target at least 44 px. Primary actions use a solid teal fill, secondary buttons use a neutral border, and cancellation uses a red outline. Statuses also have text labels. Focus receives an explicit outline in the workspace and navigation.

Below 768 px, the compact application bar contains the navigation toggle. At tablet widths the workspace has more padding and permitted grids gain columns as content fits. At 1024 px and wider, the navigation is persistent and the record, job and download tables replace their mobile cards. The record table scrolls inside its own container. The cards and tables share state and underlying records.

The record editor and video viewer use native dialogs. Record findings explain ineligibility in text. Expandable cards expose details on touch and keyboard. The layout includes safe-area padding and honors reduced motion. The [responsive checklist](RESPONSIVE-TESTING.md) covers viewport and keyboard acceptance.

Execution paths, prompts and URLs wrap within their containers. The record list indicates when it is loading and temporarily prevents interaction with the previous page. Jobs groups its status counts and filters above the results. Jobs and Downloads display timestamps in the browser's local format.
