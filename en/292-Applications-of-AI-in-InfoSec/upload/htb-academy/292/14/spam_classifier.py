#!/usr/bin/env python3
"""Spam Classifier - HTB Academy Module 292, Section 14"""

import requests
import zipfile
import io
import os
import re
import json
import pandas as pd
import numpy as np
import nltk
from nltk.tokenize import word_tokenize
from nltk.corpus import stopwords
from nltk.stem import PorterStemmer
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.model_selection import GridSearchCV
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import Pipeline
import joblib

# --- Step 1: Download NLTK data ---
nltk.download("punkt", quiet=True)
nltk.download("punkt_tab", quiet=True)
nltk.download("stopwords", quiet=True)

# --- Step 2: Download and extract dataset ---
url = "https://archive.ics.uci.edu/static/public/228/sms+spam+collection.zip"
print("[*] Downloading SMS Spam Collection dataset...")
response = requests.get(url, verify=False)
assert response.status_code == 200, "Download failed"
with zipfile.ZipFile(io.BytesIO(response.content)) as z:
    z.extractall("sms_spam_collection")
print("[+] Dataset downloaded and extracted")

# --- Step 3: Load dataset ---
df = pd.read_csv(
    "sms_spam_collection/SMSSpamCollection",
    sep="\t",
    header=None,
    names=["label", "message"],
)
print(f"[*] Loaded {len(df)} messages")

# Remove duplicates
df = df.drop_duplicates()
print(f"[*] After dedup: {len(df)} messages")

# --- Step 4: Preprocessing ---
# Lowercase
df["message"] = df["message"].str.lower()

# Remove non-essential punctuation and numbers, keep $ and !
df["message"] = df["message"].apply(lambda x: re.sub(r"[^a-z\s$!]", "", x))

# Tokenize
df["message"] = df["message"].apply(word_tokenize)

# Remove stop words
stop_words = set(stopwords.words("english"))
df["message"] = df["message"].apply(lambda x: [word for word in x if word not in stop_words])

# Stemming
stemmer = PorterStemmer()
df["message"] = df["message"].apply(lambda x: [stemmer.stem(word) for word in x])

# Rejoin tokens
df["message"] = df["message"].apply(lambda x: " ".join(x))

print("[+] Preprocessing complete")
print(df["message"].head(3))

# --- Step 5: Feature extraction ---
vectorizer = CountVectorizer(min_df=1, max_df=0.9, ngram_range=(1, 2))
y = df["label"].apply(lambda x: 1 if x == "spam" else 0)

# --- Step 6: Train with GridSearchCV ---
pipeline = Pipeline([
    ("vectorizer", vectorizer),
    ("classifier", MultinomialNB())
])

param_grid = {
    "classifier__alpha": [0.01, 0.1, 0.15, 0.2, 0.25, 0.5, 0.75, 1.0]
}

print("[*] Training with GridSearchCV (5-fold CV)...")
grid_search = GridSearchCV(pipeline, param_grid, cv=5, scoring="f1")
grid_search.fit(df["message"], y)

best_model = grid_search.best_estimator_
print(f"[+] Best parameters: {grid_search.best_params_}")
print(f"[+] Best F1 score: {grid_search.best_score_:.4f}")

# --- Step 7: Save model ---
model_filename = "spam_detection_model.joblib"
joblib.dump(best_model, model_filename)
print(f"[+] Model saved to {model_filename}")

# --- Step 8: Quick local evaluation ---
def preprocess_message(message):
    message = message.lower()
    message = re.sub(r"[^a-z\s$!]", "", message)
    tokens = word_tokenize(message)
    tokens = [word for word in tokens if word not in stop_words]
    tokens = [stemmer.stem(word) for word in tokens]
    return " ".join(tokens)

test_messages = [
    "Congratulations! You've won a $1000 Walmart gift card. Go to http://bit.ly/1234 to claim now.",
    "Hey, are we still meeting up for lunch today?",
    "FREE entry in a weekly competition to win an iPad. Just text WIN to 80085 now!",
]
processed = [preprocess_message(m) for m in test_messages]
preds = best_model.predict(processed)
for msg, pred in zip(test_messages, preds):
    print(f"  {'SPAM' if pred == 1 else 'HAM '} | {msg[:60]}")

print("\n[*] Done. Ready to upload.")
