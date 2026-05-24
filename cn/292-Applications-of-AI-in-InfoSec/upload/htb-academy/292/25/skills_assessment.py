#!/usr/bin/env python3
"""Skills Assessment v2 - IMDB Sentiment Analysis with TF-IDF + SVM"""

import os
import re
import json
import pandas as pd
import numpy as np
import nltk
from nltk.tokenize import word_tokenize
from nltk.corpus import stopwords
from nltk.stem import PorterStemmer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.svm import LinearSVC
from sklearn.pipeline import Pipeline
from sklearn.model_selection import cross_val_score
import joblib

nltk.download("punkt", quiet=True)
nltk.download("punkt_tab", quiet=True)
nltk.download("stopwords", quiet=True)

# --- Load dataset ---
with open("train.json") as f:
    train_data = json.load(f)
df = pd.DataFrame(train_data)
df = df.drop_duplicates(subset=['text'])
print(f"[*] {len(df)} reviews")

# --- Preprocess ---
stop_words = set(stopwords.words("english"))
stemmer = PorterStemmer()

def preprocess(text):
    text = str(text).lower()
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[^a-z\s$!]", "", text)
    tokens = word_tokenize(text)
    tokens = [w for w in tokens if w not in stop_words]
    tokens = [stemmer.stem(w) for w in tokens]
    return " ".join(tokens)

print("[*] Preprocessing...")
df['processed'] = df['text'].apply(preprocess)
y = df['label'].astype(int)
print("[+] Done")

# --- Train TF-IDF + LinearSVC ---
pipeline = Pipeline([
    ("vectorizer", TfidfVectorizer(min_df=2, max_df=0.9, ngram_range=(1, 2), max_features=80000, sublinear_tf=True)),
    ("classifier", LinearSVC(C=1.0, max_iter=10000))
])

print("[*] Cross-validation (5-fold)...")
scores = cross_val_score(pipeline, df['processed'], y, cv=5, scoring='f1')
print(f"[+] F1 scores: {scores}")
print(f"[+] Mean F1: {scores.mean():.4f}")

print("[*] Training on full dataset...")
pipeline.fit(df['processed'], y)

model_filename = "skills_assessment.joblib"
joblib.dump(pipeline, model_filename)
print(f"[+] Model saved to {model_filename}")
