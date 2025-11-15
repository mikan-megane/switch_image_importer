import os
import subprocess
import time
import requests
import re
import json
from flask import Flask, render_template, jsonify, send_from_directory, request

# --- Raspberry Pi 設定 ---
WIFI_IFACE = "wlan0"
PHOTO_DIR = "photos"
WEB_PORT = 5000
SWITCH_IP = "192.168.0.1"

# --- Flask アプリ設定 ---
app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = PHOTO_DIR

# フォルダが存在しない場合は作成
if not os.path.exists(PHOTO_DIR):
    os.makedirs(PHOTO_DIR)

# --- ヘルパー関数: ディレクトリ初期化 ---
def clean_photo_directory():
    """photosフォルダ内の全てのファイルを削除する"""
    print(f"[{PHOTO_DIR}] フォルダ内の既存ファイルを削除中...")
    try:
        for filename in os.listdir(PHOTO_DIR):
            file_path = os.path.join(PHOTO_DIR, filename)
            if os.path.isfile(file_path) or os.path.islink(file_path):
                os.unlink(file_path)
        print(f"[{PHOTO_DIR}] フォルダの初期化が完了しました。")
        return True
    except Exception as e:
        print(f"エラー: {PHOTO_DIR} フォルダの初期化に失敗しました: {e}")
        return False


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

    if result.returncode != 0:
        print(f"接続失敗:\n{result.stderr}")
        return False
        
    print(f"接続成功: {ssid}")

    # pingによる接続確認
    print(f"Switch ({SWITCH_IP}) にpingで到達するのを待機中...")
    ping_cmd = ['ping', '-c', '1', '-W', '1', SWITCH_IP] 
    for i in range(10): 
        try:
            subprocess.run(ping_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(f"Switchに到達しました (試行{i+1}回)。")
            return True
        except subprocess.CalledProcessError:
            time.sleep(1)
            
    print("エラー: 10秒以内にSwitchに到達できませんでした。")
    return False

# --- ヘルパー関数: Wi-Fi切断 ---
def disconnect_from_switch(ssid):
    print(f"{ssid} から切断...")
    conn_name = ssid # nmcli con downは接続名を使う
    try:
        # アクティブな接続を非アクティブ化する（接続を解除する）
        subprocess.run(['sudo', 'nmcli', 'con', 'down', conn_name], 
                       capture_output=True, text=True, check=True, timeout=10)
        print(f"接続 '{ssid}' が正常に非アクティブ化されました。")
    except subprocess.CalledProcessError as e:
        print(f"警告: 切断中にエラーが発生しました (既に切断済みの可能性があります): {e.stderr.strip()}")

    print("切断完了。")


# --- ヘルパー関数: 写真ダウンロード ---
def fetch_photos_from_switch():
    
    JSON_URL = f"http://{SWITCH_IP}/data.json"
    downloaded_files = []
    
    try:
        # JSONファイルを取得
        print(f"requests.get({JSON_URL}) を実行中...")
        response = requests.get(JSON_URL, timeout=10)
        print(f"JSON取得のHTTPステータスコード: {response.status_code}")
        response.raise_for_status() 
        data = response.json()

        file_names = data.get('FileNames', [])
        
        if not file_names:
            print("⚠️ JSONからFileNamesが見つかりませんでした。またはファイルが0枚です。")
            return []

        # ダウンロードロジック
        for filename in file_names:
            img_url_full = f"http://{SWITCH_IP}/img/{filename}"
            save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)

            # ダウンロード済みチェックを削除 (clean_photo_directoryで全て削除されるため)
            img_data = requests.get(img_url_full).content
            with open(save_path, 'wb') as f:
                f.write(img_data)
            print(f"ダウンロード完了: {filename}")
            
            downloaded_files.append(filename)

        return downloaded_files

    except requests.exceptions.ConnectionError as e:
        print(f"エラー: Switchに接続できません。ConnectionError: {e}")
        raise ConnectionError(f"Switchへの接続に失敗しました: {e}") 
    except requests.exceptions.HTTPError as e:
        print(f"エラー: Switch Webサーバーがエラーを返しました。HTTPError: {e}")
        raise Exception(f"Switch Webサーバーエラー: {e}") 
    except Exception as e:
        print(f"データ取得中に予期せぬエラー: {e}")
        raise Exception(f"データ取得中に予期せぬエラー: {e}")

# --- APIエンドポイント: /run_import (POST処理) ---
@app.route('/run_import', methods=['POST'])
def run_import():
    data = request.get_json()
    ssid = data.get('ssid')
    password = data.get('password')

    if not ssid or not password:
        return jsonify({"error": "Wi-Fi情報が不足しています。"}), 400
    print([ssid, password])

    try:
        # 1. フォルダの初期化
        if not clean_photo_directory():
            raise Exception("写真フォルダの初期化に失敗しました。")

        # 2. SwitchへWi-Fi接続
        if not connect_to_switch(ssid, password):
            raise ConnectionError("SwitchへのWi-Fi接続に失敗しました。")
        
        # 3. 写真のダウンロード
        files = fetch_photos_from_switch()
        
        # 4. SwitchからWi-Fi切断
        disconnect_from_switch(ssid)

        if files is None:
            return jsonify({"error": "写真のダウンロードに失敗しました。Switchの画面を確認してください。"}), 500

        return jsonify({"files": files})

    except ConnectionError as e:
        disconnect_from_switch(ssid)
        return jsonify({'error': f'接続エラー: {e}'}), 503 
        
    except Exception as e:
        print(f"--- FATAL PYTHON ERROR ---: {e}")
        disconnect_from_switch(ssid)
        return jsonify({'error': f'サーバーで予期せぬエラーが発生しました: {e}'}), 500


# --- Webページ表示: / (GETでWi-Fi情報を受け取る) ---
@app.route('/')
def index():
    return render_template('index.html')

# --- 静的ファイル配信: /photos/<filename> ---
@app.route('/photos/<filename>')
def serve_photo(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

# --- サーバー起動 ---
if __name__ == '__main__':
    print(f"サーバー起動中 https://[RaspberryPiのIP]:{WEB_PORT}")
    
    app.run(host='0.0.0.0', port=WEB_PORT)