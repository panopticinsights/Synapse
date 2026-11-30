# -*- coding: utf-8 -*-
"""Кластеризация профилей по Набору C (KMeans)."""

import os, json
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

from .names import CLUSTER_NAMES, CLUSTER_DESCRIPTIONS, CLUSTER_COLORS


FEATURE_COLS = ['radicalism', 'conformity', 'aggression', 'dogmatism',
                'polarization', 'influence']


# Идеальные профили (паттерны) для каждого имени (в шкале 0-100)
_TARGET_PROFILES = {
    0: {'radicalism': 0, 'conformity': 95, 'aggression': 0, 'dogmatism': 0,
        'polarization': 20, 'influence': 100},   # Влиятельные конформисты
    1: {'radicalism': 50, 'conformity': 80, 'aggression': 30, 'dogmatism': 5,
        'polarization': 100, 'influence': 10},    # Радикальные поляризаторы
    2: {'radicalism': 0, 'conformity': 0, 'aggression': 0, 'dogmatism': 100,
        'polarization': 0, 'influence': 0},        # Автономные догматики
    3: {'radicalism': 0, 'conformity': 50, 'aggression': 0, 'dogmatism': 0,
        'polarization': 10, 'influence': 5},      # Умеренные конформисты
    4: {'radicalism': 100, 'conformity': 80, 'aggression': 100, 'dogmatism': 5,
        'polarization': 30, 'influence': 50},     # Радикальные агрессоры
}

def _assign_names(centers):
    """Оптимальное назначение имён кластерам (Hungarian algorithm)."""
    from scipy.optimize import linear_sum_assignment
    import numpy as np

    cids = centers['cluster_id'].tolist()
    C = centers[FEATURE_COLS].values.astype(float)
    T = np.array([[_TARGET_PROFILES[nid][col] for col in FEATURE_COLS]
                  for nid in range(len(_TARGET_PROFILES))], dtype=float)

    # стандартизация вместе (по колонкам)
    all_data = np.vstack([C, T])
    mu = all_data.mean(axis=0)
    sd = all_data.std(axis=0)
    sd[sd == 0] = 1
    Cn = (C - mu) / sd
    Tn = (T - mu) / sd

    # cost matrix: euclidean distance
    cost = np.zeros((len(cids), len(_TARGET_PROFILES)))
    for i in range(len(cids)):
        for j in range(len(_TARGET_PROFILES)):
            cost[i, j] = np.linalg.norm(Cn[i] - Tn[j])

    row_ind, col_ind = linear_sum_assignment(cost)
    mapping = {}
    for r, c in zip(row_ind, col_ind):
        mapping[cids[r]] = int(c)
    return mapping


def cluster_profiles(df, n_clusters=None, random_state=42):
    """Кластеризует DataFrame профилей. Возвращает (df, centers_df, mapping, scaler)."""
    X = df[FEATURE_COLS].values
    scaler = StandardScaler()
    Xs = scaler.fit_transform(X)

    if n_clusters is None:
        best_k, best_sil = 3, -1
        for k in range(3, min(12, len(df) // 15 + 1)):
            km = KMeans(n_clusters=k, random_state=random_state, n_init=10)
            labels = km.fit_predict(Xs)
            if len(set(labels)) < 2:
                continue
            sil = silhouette_score(Xs, labels)
            if sil > best_sil:
                best_sil = sil
                best_k = k
        n_clusters = best_k

    km = KMeans(n_clusters=n_clusters, random_state=random_state, n_init=10)
    labels = km.fit_predict(Xs)
    df = df.copy()
    df['cluster_id'] = labels

    centers = df.groupby('cluster_id').agg(
        size=('name', 'count'),
        **{col: (col, 'mean') for col in FEATURE_COLS},
    ).reset_index()
    mapping = _assign_names(centers)
    df['cluster_name_id'] = df['cluster_id'].map(mapping)
    df['cluster_name'] = df['cluster_name_id'].map(CLUSTER_NAMES)
    df['cluster_color'] = df['cluster_name_id'].map(CLUSTER_COLORS)

    centers['name_id'] = centers['cluster_id'].map(mapping)
    centers['cluster_name'] = centers['name_id'].map(CLUSTER_NAMES)

    return df, centers, mapping, scaler, Xs


def load_results(path):
    """Загружает cluster_results.csv."""
    return pd.read_csv(path)
