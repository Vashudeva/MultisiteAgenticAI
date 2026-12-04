"""MCP server (stdio) exposing the deterministic tools.

Started automatically by the agent:  python -m msai_agent.mcp_server  (site from MSAI_SITE)
Nothing may be printed to stdout here: stdout carries the MCP messages.
"""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import tools
from .config import settings

mcp = FastMCP(f"msai-insar-{settings().site_key}", log_level="WARNING")


@mcp.tool()
def server_status() -> dict:
    """Tool API version, available datasets and the work folder."""
    return tools.status()


@mcp.tool()
def list_datasets() -> dict:
    """List the InSAR products, their dates and the registered sites."""
    return tools.run("datasets")


@mcp.tool()
def inspect_dataset(dataset: str) -> dict:
    """Overview of one product: points, dates, velocity range, elevation, extent."""
    return tools.run("inspect", dataset)


@mcp.tool()
def analyse_point(dataset: str, point_id: int, correction: str = "none") -> dict:
    """Time series, linear rate and residuals of one measurement point."""
    return tools.run("point", dataset, point_id=point_id, correction=correction)


@mcp.tool()
def study_seasonality(dataset: str, point_id: int, correction: str = "none") -> dict:
    """Trend plus annual harmonic for one point."""
    return tools.run("seasonal", dataset, point_id=point_id, correction=correction)


@mcp.tool()
def study_changepoint(dataset: str, point_id: int, correction: str = "none") -> dict:
    """Exploratory one-break continuous piecewise-linear fit for one point."""
    return tools.run("changepoint", dataset, point_id=point_id, correction=correction)


@mcp.tool()
def analyse_area(dataset: str, longitude: float, latitude: float, radius_m: float = 200.0,
                 correction: str = "none") -> dict:
    """Median history of the points within radius_m of a coordinate."""
    return tools.run("area", dataset, longitude=longitude, latitude=latitude, radius_m=radius_m,
                     correction=correction)


@mcp.tool()
def analyse_area_around_point(dataset: str, point_id: int, radius_m: float = 200.0,
                              correction: str = "none") -> dict:
    """Median history of the points within radius_m of a measurement point."""
    return tools.run("area_point", dataset, point_id=point_id, radius_m=radius_m, correction=correction)


@mcp.tool()
def analyse_site(dataset: str, site: str, correction: str = "none") -> dict:
    """Median history of a registered site (structure, zone or sector)."""
    return tools.run("site", dataset, site=site, correction=correction)


@mcp.tool()
def zone_double_differences(dataset: str, correction: str = "none") -> dict:
    """Rate of each zone of the configured group relative to the median of all its zones (95% interval)."""
    return tools.run("zones", dataset, correction=correction)


@mcp.tool()
def list_clusters(dataset: str, correction: str = "none") -> dict:
    """Candidate clusters of a product, the nearest to the reference point first."""
    return tools.run("clusters", dataset, correction=correction)


@mcp.tool()
def find_cluster(dataset: str, point_id: int, correction: str = "none") -> dict:
    """Which candidate cluster contains a point."""
    return tools.run("cluster_lookup", dataset, point_id=point_id, correction=correction)


@mcp.tool()
def analyse_cluster(dataset: str, cluster_id: int, correction: str = "none") -> dict:
    """Median and inter-quartile history of one candidate cluster."""
    return tools.run("cluster_series", dataset, cluster_id=cluster_id, correction=correction)


@mcp.tool()
def elevation_check(dataset: str) -> dict:
    """Displacement-elevation gradient and how much screening changes after adjusting for it."""
    return tools.run("elevation_check", dataset)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
