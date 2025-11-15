import os
import subprocess
import time
import requests
import re # QRコード文字列解析用
from bs4 import BeautifulSoup
from flask import Flask, render_template, jsonify, send_from_directory, request

# --- Raspberry Pi 設定 ---
WIFI_IFACE = "wlan0"  # 内蔵Wi-Fi
PHOTO_DIR = "photos"  # 写真を保存するディレクトリ
WEB_PORT = 5000       # Webサーバーのポート
SWITCH_IP = "192.168.0.1"

# --- Flask アプリ設定 ---
app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = PHOTO_DIR

# --- ヘルパー関数: Wi-Fi接続 ---
def connect_to_switch(ssid, password):
    print(f"[{WIFI_IFACE}] を {ssid} に接続試行...")
    try:
        # 既存の接続プロファイルを削除
        subprocess.run(['sudo', 'nmcli', 'con', 'delete', ssid], capture_output=True)
    except Exception:
        pass

    # 接続試行
    cmd = [
        'sudo', 'nmcli', 'dev', 'wifi', 'connect',
        ssid, 'password', password, 'ifname', WIFI_IFACE
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    if result.returncode == 0:
        print(f"接続成功: {ssid}")
        time.sleep(5) # IP割り当て待ち
        return True
    else:
        print(f"接続失敗:\n{result.stderr}")
        return False

# --- ヘルパー関数: Wi-Fi切断 ---
def disconnect_from_switch(ssid):
    print(f"{ssid} から切断...")
    try:
        subprocess.run(['sudo', 'nmcli', 'con', 'down', ssid], timeout=10)
        subprocess.run(['sudo', 'nmcli', 'con', 'delete', ssid], timeout=10)
        print("切断完了。")
    except Exception as e:
        print(f"切断中にエラー: {e}")

# --- ヘルパー関数: 写真ダウンロード ---
def fetch_photos_from_switch():
    import json
    
    # JSONのアクセス先
    JSON_URL = f"http://{SWITCH_IP}/data.json"
    downloaded_files = []
    
    try:
        # JSONファイルを取得
        response = requests.get(JSON_URL, timeout=10)
        print(f"JSON取得のHTTPステータスコード: {response.status_code}")
        response.raise_for_status() 
        data = response.json()

        # JSONの構造からFileNamesを取得
        file_names = data.get('FileNames', [])
        
        if not file_names:
            print("⚠️ JSONからFileNamesが見つかりませんでした。またはファイルが0枚です。")
            return []

        # ダウンロードロジック
        for filename in file_names:
            # HTMLソースから推測される画像パス: /img/ を使用
            img_url_full = f"http://{SWITCH_IP}/img/{filename}"
            save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)

            print(f"画像URL構築: {img_url_full}")
            
            if not os.path.exists(save_path):
                img_data = requests.get(img_url_full).content
                with open(save_path, 'wb') as f:
                    f.write(img_data)
                print(f"ダウンロード完了: {filename}")
            else:
                print(f"スキップ (既に存在): {filename}")
            
            downloaded_files.append(filename)

        return downloaded_files

    except requests.exceptions.ConnectionError as e:
        print(f"エラー: Switchに接続できません。ConnectionError: {e}")
        return None
    except requests.exceptions.HTTPError as e:
        print(f"エラー: Switch Webサーバーがエラーを返しました。HTTPError: {e}")
        return None
    except Exception as e:
        print(f"データ取得中に予期せぬエラー: {e}")
        return None

# --- APIエンドポイント: /run_import (POST処理) ---
# 実際のインポート処理を実行するエンドポイント。フロントエンドから呼び出されます。
@app.route('/run_import', methods=['POST'])
def run_import():
    data = request.get_json()
    ssid = data.get('ssid')
    password = data.get('password')

    if not ssid or not password:
        return jsonify({"error": "Wi-Fi情報が不足しています。"}), 400
    print([ssid,password])

    # 1. SwitchへWi-Fi接続
    if not connect_to_switch(ssid, password):
        return jsonify({"error": "SwitchへのWi-Fi接続に失敗しました。"}), 500
    

    # 2. 写真のダウンロード
    files = fetch_photos_from_switch()

    # 3. SwitchからWi-Fi切断 (重要！)
    disconnect_from_switch(ssid)

    if files is None:
        return jsonify({"error": "写真のダウンロードに失敗しました。Switchの画面を確認してください。"}), 500

    return jsonify({"files": files})

# --- Webページ表示: / (GETでWi-Fi情報を受け取る) ---
@app.route('/')
def index():
    # ★★★ 修正箇所: パラメータ取得とデータ構築を完全に削除 ★★★
    # 単にテンプレートをレンダリングするだけにする
    return render_template('index.html')

# --- 静的ファイル配信: /photos/<filename> ---
@app.route('/photos/<filename>')
def serve_photo(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

# --- サーバー起動 ---
# openssl req -newkey rsa:2048 -nodes -keyout key.pem -x509 -days 365 -out cert.pem
if __name__ == '__main__':
    print(f"サーバー起動中 https://[RaspberryPiのIP]:{WEB_PORT}")
    
    # 秘密鍵(key.pem)と証明書(cert.pem)を指定してHTTPSで起動
    app.run(host='0.0.0.0', port=WEB_PORT)
