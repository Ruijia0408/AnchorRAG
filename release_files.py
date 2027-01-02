"""Source files shipped to Windows clients. Preserve the flat 1.2 updater layout."""
import re

# Older archives remain readable when an existing install has no receipt.
REQUIRED = frozenset({'VERSION', 'control.py', 'rag.py', 'dbcore.py', 'idle_index.py',
                      'console/app.js', 'console/index.html', 'requirements.txt'})
CONSOLE_SCRIPTS = frozenset({
    'icons.js', 'studio.js', 'api.js', 'core.js', 'actions.js', 'viewer.js', 'dashboard.js',
    'documents.js', 'preferences.js', 'imports.js', 'setup.js', 'layouts.js', 'app.js',
    'theme-boot.js',
})
# Explicit so a missing lazy import or worker is detected even when startup succeeds.
MODULES = frozenset("""
adaptive_summary align_dml anchor_qa app_paths asr_backend asr_policy asr_runtime asr_vulkan
asr_worker audio_local auto_tune catalog components control course5 course_cards course_prepare
course_read course_report course_review course_store course_styles dbcore desktop_actions
desktop_http device_load document_paths documents fact_check fact_model fact_plan
fact_retrieval fact_review fact_sources file_identity file_import frame_selection idle_index
index_state inference_runtime library3 lite_receipts lite_risk localvision maintenance
material_notes mcp_clients mcp_tools media_decode media_fetch media_store media_timeline
media_transcript media_v1 model_manifest page_formats page_reader pages3 personal
personal_store phrase_rank policy qalign rag record_viewer release_files retrieval_evidence
retrieval_ranking retrieval_runtime retrieval_service rounds setup_probe source speech
structure study_review study_studio summary_flow summary_store summary_validation updater
usage3 video3 video_align video_evidence video_fast vision_backend vision_session visual_cache
visual_recovery
""".split())
CONSOLE_ASSETS = CONSOLE_SCRIPTS | {
    'console.ico', 'inbox.svg', 'index.html', 'logo.svg', 'lucide-static-LICENSE.txt',
    'manifest.json', 'manual.svg', 'style.css', 'v6.css',
}
CURRENT = REQUIRED | {name + '.py' for name in MODULES} | {
    'console/' + name for name in CONSOLE_ASSETS
} | {'start_console.bat', 'start_index.bat', 'start_memory.bat', 'setup.bat', 'setup.ps1'}
INSTALL_ONLY = frozenset({
    'agent-presets/dsh_cordis.patch.example.yml', 'agent-presets/mcp_config.example.json',
    'agent-presets/rules/local-rag.md', 'agent-presets/skills/course-synthesis/SKILL.md',
})


def managed(name):
    return name in {'VERSION', 'LICENSE', 'README.md', 'OPERATIONS.md', 'CHANGELOG.md',
                    'requirements.txt', 'requirements-media.txt', 'setup.ps1', 'setup.bat',
                    'start_console.bat', 'start_index.bat', 'start_memory.bat'} or bool(
        re.fullmatch(r'(?:scripts/)?[a-zA-Z0-9_]+\.py|console/[\w-]+\.(?:js|css|svg|ico|html|json|txt)', name))


def installation_files(tracked):
    """Select from the Git inventory, never by walking the live data directory."""
    files = {name for name in tracked if managed(name) or name in INSTALL_ONLY}
    missing = (CURRENT | INSTALL_ONLY) - files
    if missing:
        raise ValueError('Missing installation files: ' + ', '.join(sorted(missing)))
    return sorted(files)
