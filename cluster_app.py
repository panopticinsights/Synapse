# -*- coding: utf-8 -*-
"""Streamlit-просмотрщик результатов кластеризации (Набор C)."""

import sys, os
BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px

from synapse_cluster import CLUSTER_NAMES, CLUSTER_DESCRIPTIONS, CLUSTER_COLORS
from synapse_cluster.cluster import FEATURE_COLS, load_results, cluster_profiles
from synapse_cluster.viz import make_scatter_figure
from synapse_cluster.parser import parse_profile
from synapse_cluster.features import compute_axes

st.set_page_config(page_title="Политические профили Telegram", layout="wide")

st.title("Политические профили пользователей Telegram")
st.caption("Кластеризация по Набору C (6 осей) · KMeans · фильтр ≥ 15 000 слов")

# --- загрузка данных ---
CSV_PATH = os.path.join(BASE, "political_profiles", "cluster_results.csv")

@st.cache_data
def load_data():
    if os.path.exists(CSV_PATH):
        return load_results(CSV_PATH)
    return None

df = load_data()

if df is None:
    st.warning("Файл cluster_results.csv не найден. Запустите сначала cluster_profiles.py.")
    st.stop()

# --- боковая панель: фильтры ---
st.sidebar.header("Фильтры")
selected_clusters = st.sidebar.multiselect(
    "Кластеры", options=sorted(df['cluster_name'].unique()),
    default=sorted(df['cluster_name'].unique()))
search = st.sidebar.text_input("Поиск по имени")
min_words = st.sidebar.slider("Мин. слов", 15000, int(df['words'].max()),
                              15000, step=1000)

filtered = df[(df['cluster_name'].isin(selected_clusters)) &
              (df['words'] >= min_words)]
if search:
    filtered = filtered[filtered['name'].str.contains(search, case=False, na=False)]

# --- профили кластеров (заголовок + описание) ---
st.header("Профили кластеров")
cols = st.columns(len(CLUSTER_NAMES))
for i, (cid, name) in enumerate(CLUSTER_NAMES.items()):
    with cols[i]:
        n = int((df['cluster_name_id'] == cid).sum()) if 'cluster_name_id' in df.columns else \
            int((df['cluster_name'] == name).sum())
        st.subheader(f"{name}")
        st.caption(f"n = {n}")
        st.write(CLUSTER_DESCRIPTIONS[cid])

# --- UMAP scatter ---
st.header("Визуализация кластеров (2D)")
# пересчёт StandardScaler + KMeans не нужен — используем сохранённые метки
from sklearn.preprocessing import StandardScaler
X = filtered[FEATURE_COLS].values
scaler = StandardScaler()
Xs = scaler.fit_transform(X)
fig, method = make_scatter_figure(filtered, Xs, method='auto')
st.plotly_chart(fig, use_container_width=True)
st.caption(f"Метод снижения размерности: {method} (UMAP если установлен, иначе t-SNE).")

# --- таблица ---
st.header("Таблица профилей")
show_cols = ['name', 'cluster_name', 'words', 'msgs', 'radicalism', 'conformity',
             'aggression', 'dogmatism', 'polarization', 'influence']
st.dataframe(filtered[show_cols].sort_values('cluster_name'),
             use_container_width=True, height=400)

# --- детальный просмотр ---
st.header("Детальный профиль")
chosen = st.selectbox("Выберите пользователя", filtered['name'].tolist())
if chosen:
    row = filtered[filtered['name'] == chosen].iloc[0]
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"### {row['name']}")
        st.write(f"**Кластер:** {row['cluster_name']}")
        st.write(f"**Слов:** {row['words']} · **Сообщений:** {row['msgs']} · **Дней:** {row['days']}")
        st.write(f"**Оригинальный кластер:** {row['cluster_orig']}")
        st.write(f"**Темы:** Язык/нация {row['theme_lang']}%, Война {row['theme_war']}%, "
                 f"Технологии {row['theme_tech']}%, Геополитика {row['theme_geo']}%")
    with c2:
        radar_df = pd.DataFrame({
            'Ось': ['Радикальность', 'Конформность', 'Агрессия', 'Догматизм',
                    'Поляризация', 'Влияние'],
            'Значение': [row['radicalism'], row['conformity'], row['aggression'],
                         row['dogmatism'], row['polarization'], row['influence']],
        })
        fig_radar = px.bar_polar(radar_df, r='Значение', theta='Ось',
                                 title="Оси профиля")
        st.plotly_chart(fig_radar, use_container_width=True)

    st.markdown("---")
    st.markdown(CLUSTER_DESCRIPTIONS[
        {v: k for k, v in CLUSTER_NAMES.items()}[row['cluster_name']]])
