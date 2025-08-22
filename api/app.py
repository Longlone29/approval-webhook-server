import os
import requests
from flask import Flask, request, jsonify
import json
import hashlib


def get_access_token(app_id, app_secret):
    url = "https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal"
    body = json.dumps({"app_id": app_id, "app_secret": app_secret})
    res = requests.post(url=url, data=body, timeout=10)
    if res.status_code != 200:
        raise ValueError(
            f"get access_token failed, status_code: {res.status_code}, response: {res.text}")

    return res.json()["tenant_access_token"]


def get_username(access_token, open_id):
    url = f"https://open.larksuite.com/open-apis/contact/v3/users/{open_id}"
    headers = {
        "Authorization": f"Bearer {access_token}"
    }
    res = requests.get(url=url, headers=headers, timeout=10)
    if res.status_code != 200:
        raise ValueError(
            f"get username failed, status_code: {res.status_code}, response: {res.text}")

    return res.json().get("data", {}).get("user", {}).get("name", "Unknown")


app = Flask(__name__)
current_file_path = os.path.dirname(os.path.abspath(__file__))
card_template_path = os.path.join(current_file_path, 'new_card.json')

# 从环境变量中安全地读取配置
GITHUB_PAT = os.environ.get('GITHUB_PAT')
GITHUB_OWNER = os.environ.get('GITHUB_OWNER')
GITHUB_REPO = os.environ.get('GITHUB_REPO')
LARK_APP_ID = os.environ.get('APP_ID')
LARK_APP_SECRET = os.environ.get('APP_SECRET')
VERIFICATION_TOKEN = os.environ.get('VERIFICATION_TOKEN')

# 启动时检查关键环境变量是否已设置
if not all([GITHUB_PAT, GITHUB_OWNER, GITHUB_REPO]):
    raise ValueError(
        "Missing required environment variables: GITHUB_PAT, GITHUB_OWNER, GITHUB_REPO")


@app.route('/', methods=['GET'])
def index():
    """一个简单的根路由，用于健康检查或测试服务是否在线。"""
    return "Hello World"


@app.route('/webhook/feishu', methods=['POST'])
def handle_feishu_webhook():
    """
    处理来自飞书/Lark 的所有回调请求。
    - 如果是 URL 验证请求，则返回 challenge。
    - 如果是卡片交互回调，则触发 GitHub Action。
    """
    payload = request.json

    # 处理飞书/Lark 的 URL 验证请求
    if payload and payload.get('challenge'):
        print("Received Feishu/Lark URL challenge, responding...")
        return jsonify({"challenge": payload['challenge']}), 200

    # 校验Verification Token
    payload_header = payload.get('header', {})
    token = payload_header.get('token', '')
    if token != VERIFICATION_TOKEN:
        print(f"Verification token not match: {token} != {VERIFICATION_TOKEN}")
        return jsonify({"error": "Verification token not match"}), 400

    # 处理卡片交互的回调
    event = payload.get('event', {})
    operator = event.get('operator', {})
    action = event.get('action', {})
    card_value = action.get('value', {})
    if not card_value or 'run_id' not in card_value or 'action' not in card_value or 'title' not in card_value:
        print(f"Invalid payload received: {payload}")
        print(f"event: {event}")
        print(f"action: {action}")
        print(f"card_value: {card_value}")
        return jsonify({"error": "Invalid payload format for card interaction"}), 400

    run_id = card_value['run_id']
    action = card_value['action']
    title = card_value['title']
    open_id = operator['open_id']

    print(f"Received card action '{action}' for run_id '{run_id}'")

    # 3. 构造并发送 GitHub API 请求
    dispatch_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/dispatches"

    headers = {
        'Accept': 'application/vnd.github.v3+json',
        'Authorization': f'token {GITHUB_PAT}'
    }

    data = {
        # 注意：这里的 event_type 必须与 GitHub Actions workflow 文件中定义的 type 完全匹配
        'event_type': 'upload_approval',
        'client_payload': {
            'run_id': str(run_id),  # 确保 run_id 是字符串
            'action': action
        }
    }

    # 4. 发送请求到 GitHub API 并处理响应
    try:
        response = requests.post(
            dispatch_url, headers=headers, json=data, timeout=10)
        # 如果请求成功，GitHub API 会返回 204 No Content
        if response.status_code >= 200 and response.status_code < 300:
            access_token = get_access_token(LARK_APP_ID, LARK_APP_SECRET)
            username = get_username(access_token, open_id)
            with open(card_template_path, 'r', encoding='utf-8') as f:
                card_json = f.read()
                card_json = card_json.replace("${{ title }}", title)
                content = username
                if action == 'approve':
                    content = f"{username} 已 通过"
                elif action == 'reject':
                    content = f"{username} 已 拒绝"

                card_json = card_json.replace("${{ content }}", content)

                return card_json, 200
        else:
            error_message = f"Failed to trigger repository_dispatch. Status: {response.status_code}, Body: {response.text}"
            print(error_message)
            return jsonify({"error": "Failed to trigger GitHub Action", "details": response.text}), 500

    except requests.exceptions.RequestException as e:
        print(f"An error occurred while sending request to GitHub: {e}")
        return jsonify({"error": "Internal server error while communicating with GitHub"}), 500


if __name__ == '__main__':
    # 本地测试时，可以直接运行 `python app.py`
    # 在生产环境中，请使用 Gunicorn 或 uWSGI 等生产级服务器
    app.run(port=3000, debug=True)
