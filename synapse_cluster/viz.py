# -*- coding: utf-8 -*-
"""Визуализация кластеров: UMAP 2D (fallback: t-SNE / PCA) + scatter."""

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from .names import CLUSTER_NAMES, CLUSTER_COLORS


def _reduce(Xs, method='auto', random_state=42):
    """Снижает размерность до 2D. method: 'umap'/'tsne'/'pca'/'auto'."""
    if method == 'auto':
        try:
            import umap
            method = 'umap'
        except ImportError:
            method = 'tsne'

    if method == 'umap':
        import umap
        reducer = umap.UMAP(n_components=2, random_state=random_state,
                            n_neighbors=15, min_dist=0.1)
        emb = reducer.fit_transform(Xs)
        title = "UMAP 2D"
    elif method == 'tsne':
        from sklearn.manifold import TSNE
        reducer = TSNE(n_components=2, random_state=random_state, perplexity=30)
        emb = reducer.fit_transform(Xs)
        title = "t-SNE 2D"
    else:
        from sklearn.decomposition import PCA
        reducer = PCA(n_components=2, random_state=random_state)
        emb = reducer.fit_transform(Xs)
        title = "PCA 2D"
    return emb, title


def make_scatter_figure(df, Xs, method='auto', title=None):
    """Создаёт Plotly scatter 2D по кластерам."""
    emb, auto_title = _reduce(Xs, method=method)
    df = df.copy()
    df['x'] = emb[:, 0]
    df['y'] = emb[:, 1]
    df['cluster_name'] = df['cluster_name_id'].map(CLUSTER_NAMES) \
        if 'cluster_name_id' in df.columns else df['cluster_name']

    fig = px.scatter(
        df, x='x', y='y', color='cluster_name',
        color_discrete_map={CLUSTER_NAMES[k]: CLUSTER_COLORS[k]
                            for k in CLUSTER_NAMES},
        hover_name='name',
        hover_data=['words', 'radicalism', 'conformity', 'aggression',
                    'dogmatism', 'polarization', 'influence'],
        title=title or f"Кластеры пользователей ({auto_title})",
        labels={'x': 'Компонента 1', 'y': 'Компонента 2',
                'cluster_name': 'Кластер'},
    )
    fig.update_traces(marker=dict(size=8, opacity=0.8,
                                 line=dict(width=0.5, color='white')))
    fig.update_layout(legend_title_text='Кластер',
                      template='plotly_white',
                      height=600)
    return fig, auto_title
