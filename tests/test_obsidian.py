from kitt.brain.obsidian import ObsidianContextReader


def test_obsidian_reader_resolves_project_and_expands_desktop(tmp_path):
    (tmp_path / "work" / "active").mkdir(parents=True)
    (tmp_path / "brain").mkdir(parents=True)
    (tmp_path / "work" / "active" / "Projeler.md").write_text(
        "| Proje | Durum | Yol | Not |\n"
        "|---|---|---|---|\n"
        "| **Film Emülasyon Addonu (Resolve) — FIXER** | Aktif | `Desktop\\fixer` | test |\n"
        "| **TEMPORAL OFX (Resolve)** | Hazır | `C:\\Users\\demo\\Desktop\\temporal` | panel |\n",
        encoding="utf-8",
    )
    (tmp_path / "brain" / "Recent Context.md").write_text(
        "# Recent Context\n\n- 2026-12-15 FIXER Resolve'da doğrulandı.\n- 2026-12-11 Descent 10 boss.\n",
        encoding="utf-8",
    )
    reader = ObsidianContextReader(tmp_path)
    projects = reader.list_projects()
    assert len(projects) == 2
    hit = reader.resolve_project("FIXER testlerini koştur")
    assert hit is not None
    assert "FIXER" in hit.name
    assert hit.path.lower().endswith(r"desktop\fixer")
    recent = reader.recent_context(max_lines=10)
    assert "FIXER Resolve'da doğrulandı" in recent
    ctx = reader.build_context_block("FIXER testlerini koştur")
    assert "FIXER" in ctx and "Recent Context" in ctx


def test_obsidian_reader_handles_missing_vault(tmp_path):
    reader = ObsidianContextReader(tmp_path / "nonexistent")
    assert reader.list_projects() == []
    assert reader.resolve_project("FIXER") is None
    assert reader.recent_context() == ""
