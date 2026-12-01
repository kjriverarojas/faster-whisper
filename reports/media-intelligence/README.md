# media-intelligence reports

Outputs of the media-intelligence skill (`.claude/skills/media-intelligence`).

| Folder | What |
| --- | --- |
| `runs/2026-12-01_public-media/` | Full pipeline on public media: a screen recording and a DNS diagram from the explainroo repo, the public-domain JFK sample (SYSTRAN test data), and Wikimedia Commons `File:Example.jpg` (two public-domain revisions). Includes Claude's analysis for each item. |
| `archive/2026-12-01_*` | Earlier test outputs moved from temporary folders: the first transcription tests, the first real-media run, and three self-test runs. |

Each item folder has `report.md` (start here), `analysis.md`,
`analysis.json`, transcript and on-screen-text files, and subtitles.
Git holds only text reports and contact sheets. `.gitignore` excludes media,
audio, frames, stage caches and run state. Downloaded originals live in
`~/media-library`, outside the repository. Paths inside reports use `~` for
the home directory and `<scratch>` for temporary folders.
