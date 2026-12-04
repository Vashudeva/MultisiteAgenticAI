"""Multisite InSAR agent: deterministic screening tools, a guarded planner, an MCP server and a
website connector, for several case sites (Kali Gandaki, Cancano, Indirasagar, ...).

Derived from the Kali Gandaki agent (kali_agent). One process serves one site (MSAI_SITE);
source products are read-only and every output goes to that site's work_root.
"""
from .config import keep_files_in_work_root, settings

__version__ = "2.0.0"
TOOL_API = "2026-12-04"

keep_files_in_work_root()

__all__ = ["settings", "__version__", "TOOL_API"]
