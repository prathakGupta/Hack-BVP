# backend-python/training/train_v2.py
import os
import sys
import numpy as np
import joblib
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler, LabelEncoder
from sklearn.metrics import classification_report, accuracy_score

try:
    import lightgbm as lgb
except ImportError:
    print("Please install lightgbm: pip install lightgbm")
    sys.exit(1)

try:
    from imblearn.over_sampling import SMOTE
except ImportError:
    print("Please install imbalanced-learn: pip install imbalanced-learn")
    sys.exit(1)

FEATURES_FILE = os.path.join(os.path.dirname(__file__), "aura_features.npz")
MODEL_DIR = os.path.join(os.path.dirname(__file__), "..", "models")

def main():
    print("=" * 60)
    print(" AuraOS -- Pipeline v2 (LightGBM)")
    print("=" * 60)

    if not os.path.exists(FEATURES_FILE):
        print(f"ERROR: Feature file not found: {FEATURES_FILE}")
        sys.exit(1)

    data = np.load(FEATURES_FILE, allow_pickle=True)
    X = data['X']
    y = data['y']
    print(f"\nLoaded {X.shape[0]} samples x {X.shape[1]} features")

    le = LabelEncoder()
    y_encoded = le.fit_transform(y)
    
    # SMOTE Oversampling
    print("\nApplying SMOTE...")
    smote = SMOTE(random_state=42)
    X_res, y_res = smote.fit_resample(X, y_encoded)
    
    X_train, X_test, y_train, y_test = train_test_split(
        X_res, y_res, test_size=0.15, random_state=42, stratify=y_res
    )
    
    scaler = StandardScaler()
    X_train_s = scaler.fit_transform(X_train)
    X_test_s = scaler.transform(X_test)

    print("\nTraining LightGBM Classifier...")
    # Parameters optimized for 103-dim acoustic features
    lgb_train = lgb.Dataset(X_train_s, y_train)
    lgb_eval = lgb.Dataset(X_test_s, y_test, reference=lgb_train)

    params = {
        'objective': 'multiclass',
        'num_class': 3,
        'metric': 'multi_error',
        'boosting_type': 'gbdt',
        'learning_rate': 0.05,
        'num_leaves': 63,
        'max_depth': 8,
        'feature_fraction': 0.8,
        'verbosity': -1
    }

    model = lgb.train(
        params,
        lgb_train,
        num_boost_round=500,
        valid_sets=[lgb_train, lgb_eval],
        callbacks=[lgb.early_stopping(stopping_rounds=50)]
    )

    preds_prob = model.predict(X_test_s)
    preds = np.argmax(preds_prob, axis=1)
    
    acc = accuracy_score(y_test, preds)
    print(f"\nModel Accuracy: {acc:.4f}")
    print(classification_report(y_test, preds, target_names=le.classes_))

    # Add acoustic ML predictor mapping so audio engine knows what these are
    # Save the model
    os.makedirs(MODEL_DIR, exist_ok=True)
    model.save_model(os.path.join(MODEL_DIR, "emotion_lgb.txt"))
    joblib.dump(scaler, os.path.join(MODEL_DIR, "feature_scaler.pkl"))
    joblib.dump(le, os.path.join(MODEL_DIR, "label_encoder.pkl"))

    print(f"\nAll models saved to {MODEL_DIR}/")

if __name__ == "__main__":
    main()
