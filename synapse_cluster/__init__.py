"""synapse_cluster — кластеризация профилей Telegram-пользователей по Набору C."""

from .names import CLUSTER_NAMES, CLUSTER_DESCRIPTIONS
from .parser import parse_profile
from .features import compute_axes
from .cluster import cluster_profiles, load_results
from .viz import make_scatter_figure as make_umap_figure

__all__ = [
    "CLUSTER_NAMES",
    "CLUSTER_DESCRIPTIONS",
    "parse_profile",
    "compute_axes",
    "cluster_profiles",
    "load_results",
    "make_umap_figure",
]
__version__ = "0.1.0"