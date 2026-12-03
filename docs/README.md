# ER Diagrams (Milestone 2)

Chen notation, as in the lecture: rectangles are entity sets, diamonds are relationship sets, ellipses are attributes (key attributes underlined, derived attributes dashed). Double lines mark total participation; 1, N and M give the cardinality ratio. Foreign keys are not drawn as attributes, since they come from the ER-to-relational mapping in [`db/schema_m2.sql`](../db/schema_m2.sql).

| Figure | Content |
|---|---|
| [Notation](er_notation.png) | Symbols used in Figures 1–5 |
| [Figure 1](er_fig1_overview.png) | Overview: 10 entity sets, 21 relationship sets, cardinalities |
| [Figure 2](er_fig2_accounts_sports.png) | User, PlayerProfile (weak), PasswordResetToken, Sport, Position, plays / prefers |
| [Figure 3](er_fig3_venues_courts.png) | Venue, Court, recursive *merged into* |
| [Figure 4](er_fig4_matches_participation.png) | Match and participation (`confirmed_count`, `fee_per_player` derived) |
| [Figure 5](er_fig5_teams_messaging.png) | Team, membership and messaging |

## Figure 1 – Overview

![ER overview](er_fig1_overview.png)
