#!/usr/bin/env python3
"""Network Anomaly Detection - HTB Academy Module 292, Section 18"""

import requests
import zipfile
import io
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, classification_report
import joblib

# --- Step 1: Download and extract dataset ---
url = "https://academy.hackthebox.com/storage/modules/292/KDD_dataset.zip"
print("[*] Downloading NSL-KDD dataset...")
response = requests.get(url, verify=False)
assert response.status_code == 200, "Download failed"
z = zipfile.ZipFile(io.BytesIO(response.content))
z.extractall('.')
print("[+] Dataset extracted")

# --- Step 2: Load dataset ---
file_path = 'KDD+.txt'
columns = [
    'duration', 'protocol_type', 'service', 'flag', 'src_bytes', 'dst_bytes',
    'land', 'wrong_fragment', 'urgent', 'hot', 'num_failed_logins', 'logged_in',
    'num_compromised', 'root_shell', 'su_attempted', 'num_root', 'num_file_creations',
    'num_shells', 'num_access_files', 'num_outbound_cmds', 'is_host_login', 'is_guest_login',
    'count', 'srv_count', 'serror_rate', 'srv_serror_rate', 'rerror_rate', 'srv_rerror_rate',
    'same_srv_rate', 'diff_srv_rate', 'srv_diff_host_rate', 'dst_host_count', 'dst_host_srv_count',
    'dst_host_same_srv_rate', 'dst_host_diff_srv_rate', 'dst_host_same_src_port_rate',
    'dst_host_srv_diff_host_rate', 'dst_host_serror_rate', 'dst_host_srv_serror_rate',
    'dst_host_rerror_rate', 'dst_host_srv_rerror_rate', 'attack', 'level'
]
df = pd.read_csv(file_path, names=columns)
print(f"[*] Loaded {len(df)} records")

# --- Step 3: Create multi-class target ---
dos_attacks = ['apache2', 'back', 'land', 'neptune', 'mailbomb', 'pod',
               'processtable', 'smurf', 'teardrop', 'udpstorm', 'worm']
probe_attacks = ['ipsweep', 'mscan', 'nmap', 'portsweep', 'saint', 'satan']
privilege_attacks = ['buffer_overflow', 'loadmdoule', 'perl', 'ps',
                     'rootkit', 'sqlattack', 'xterm']
access_attacks = ['ftp_write', 'guess_passwd', 'http_tunnel', 'imap',
                  'multihop', 'named', 'phf', 'sendmail', 'snmpgetattack',
                  'snmpguess', 'spy', 'warezclient', 'warezmaster',
                  'xclock', 'xsnoop']

def map_attack(attack):
    if attack in dos_attacks:
        return 1
    elif attack in probe_attacks:
        return 2
    elif attack in privilege_attacks:
        return 3
    elif attack in access_attacks:
        return 4
    else:
        return 0

df['attack_map'] = df['attack'].apply(map_attack)

# --- Step 4: Encode categorical variables ---
features_to_encode = ['protocol_type', 'service']
encoded = pd.get_dummies(df[features_to_encode])

# --- Step 5: Select numeric features ---
numeric_features = [
    'duration', 'src_bytes', 'dst_bytes', 'wrong_fragment', 'urgent', 'hot',
    'num_failed_logins', 'num_compromised', 'root_shell', 'su_attempted',
    'num_root', 'num_file_creations', 'num_shells', 'num_access_files',
    'num_outbound_cmds', 'count', 'srv_count', 'serror_rate',
    'srv_serror_rate', 'rerror_rate', 'srv_rerror_rate', 'same_srv_rate',
    'diff_srv_rate', 'srv_diff_host_rate', 'dst_host_count', 'dst_host_srv_count',
    'dst_host_same_srv_rate', 'dst_host_diff_srv_rate',
    'dst_host_same_src_port_rate', 'dst_host_srv_diff_host_rate',
    'dst_host_serror_rate', 'dst_host_srv_serror_rate', 'dst_host_rerror_rate',
    'dst_host_srv_rerror_rate'
]

# --- Step 6: Combine features ---
train_set = encoded.join(df[numeric_features])
multi_y = df['attack_map']

# --- Step 7: Split data ---
train_X, test_X, train_y, test_y = train_test_split(train_set, multi_y, test_size=0.2, random_state=1337)
multi_train_X, multi_val_X, multi_train_y, multi_val_y = train_test_split(train_X, train_y, test_size=0.3, random_state=1337)

print(f"[*] Train: {len(multi_train_X)}, Val: {len(multi_val_X)}, Test: {len(test_X)}")

# --- Step 8: Train model ---
print("[*] Training RandomForest model...")
rf_model_multi = RandomForestClassifier(random_state=1337)
rf_model_multi.fit(multi_train_X, multi_train_y)
print("[+] Training complete")

# --- Step 9: Evaluate ---
multi_predictions = rf_model_multi.predict(multi_val_X)
accuracy = accuracy_score(multi_val_y, multi_predictions)
f1 = f1_score(multi_val_y, multi_predictions, average='weighted')
print(f"[*] Validation - Accuracy: {accuracy:.4f}, F1: {f1:.4f}")

test_preds = rf_model_multi.predict(test_X)
test_acc = accuracy_score(test_y, test_preds)
test_f1 = f1_score(test_y, test_preds, average='weighted')
print(f"[*] Test - Accuracy: {test_acc:.4f}, F1: {test_f1:.4f}")

class_labels = ['Normal', 'DoS', 'Probe', 'Privilege', 'Access']
print(classification_report(test_y, test_preds, target_names=class_labels))

# --- Step 10: Save model ---
model_filename = 'network_anomaly_detection_model.joblib'
joblib.dump(rf_model_multi, model_filename)
print(f"[+] Model saved to {model_filename}")
