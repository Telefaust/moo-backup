# Moodle plugins (Moo-backup)

## local_backupnotice

Version 1.0.3 (2026122400). Site-wide banner while `dataroot/backup-notice.json` exists.

| Artifact | Path |
|----------|------|
| Install ZIP | `dist/local_backupnotice_moodle40-*.zip` |
| Source | [`local/backupnotice/`](local/backupnotice/) |
| Documentation | [`local/backupnotice/README.md`](local/backupnotice/README.md) |

## quizaccess_backupnotice

Version 1.0.4 (2026122900) coordinates new and pre-created attempts via a shared request lock and the maintenance notice. Active attempts can continue. Both plugins use generic maintenance messages. See [the coordination protocol](../docs/site-lock.md) before upgrading.

| Artifact | Path |
|----------|------|
| Install ZIP | `dist/quizaccess_backupnotice_moodle40-*.zip` |
| Source | [`quizaccess/backupnotice/`](quizaccess/backupnotice/) |
| Moodle path | `mod/quiz/accessrule/backupnotice/` |

Install via **Site administration → Plugins → Install plugins**. Plugin type: **Quiz access rule**, folder **`backupnotice`**.

Build both ZIPs from the repository root before installing from source:

```bash
python moodle-plugin/build-zip.py
```

The archive root must contain `backupnotice/` with forward-slash paths only.
