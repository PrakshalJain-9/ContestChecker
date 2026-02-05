import socket
import threading
import os
import subprocess
import csv
import json
import shutil
import re
from datetime import datetime

# --- CONFIGURATION ---
HOST = '0.0.0.0'
PORT = 9999
PROBLEMS_DIR = "problems"
RESULTS_DIR = "results"
TEMP_DIR = "temp_execution"
TIMEOUT = 3 

# File Paths
HISTORY_FILE = os.path.join(RESULTS_DIR, "history.csv")
LEADERBOARD_FILE = os.path.join(RESULTS_DIR, "leaderboard.csv")

for d in [RESULTS_DIR, TEMP_DIR, PROBLEMS_DIR]:
    os.makedirs(d, exist_ok=True)

# Initialize History CSV with 'Client_IP' column
if not os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE, 'w', newline='') as f:
        writer = csv.writer(f)
        # Added "Client_IP" to header
        writer.writerow(["Timestamp", "Player", "Q_ID", "Verdict", "CharCount", "Language", "Client_IP"])

def get_java_class_name(code):
    match = re.search(r'public\s+class\s+(\w+)', code)
    if match: return match.group(1)
    return "Main"

def compile_and_run(run_dir, filename, input_path, language):
    filepath = os.path.join(run_dir, filename)
    base = os.path.splitext(filename)[0]
    
    compile_cmd = None
    run_cmd = None
    
    if language == 'c':
        compile_cmd = ['gcc', filename, '-o', base]
        run_cmd = [f'./{base}']
    elif language == 'cpp':
        compile_cmd = ['g++', filename, '-o', base]
        run_cmd = [f'./{base}']
    elif language == 'java':
        compile_cmd = ['javac', filename]
        run_cmd = ['java', base]
    elif language == 'py':
        run_cmd = ['python3', filename]

    try:
        if compile_cmd:
            subprocess.run(compile_cmd, cwd=run_dir, check=True, capture_output=True)
            
        with open(input_path, 'r') as infile:
            res = subprocess.run(
                run_cmd, 
                cwd=run_dir,
                stdin=infile, 
                capture_output=True, 
                text=True, 
                timeout=TIMEOUT
            )
            return res.stdout.strip(), True, "Run Success"

    except subprocess.CalledProcessError:
        return "", False, "COMPILE_ERROR"
    except subprocess.TimeoutExpired:
        return "", False, "TIME_LIMIT_EXCEEDED"
    except Exception:
        return "", False, "RUNTIME_ERROR"

def update_leaderboard():
    player_stats = {} 
    if not os.path.exists(HISTORY_FILE): return

    with open(HISTORY_FILE, 'r') as f:
        reader = csv.DictReader(f)
        for row in reader:
            p, q, v = row['Player'], row['Q_ID'], row['Verdict']

            if p not in player_stats:
                player_stats[p] = {'solved': set(), 'wrongs_per_q': {}}
            if q not in player_stats[p]['wrongs_per_q']:
                player_stats[p]['wrongs_per_q'][q] = 0

            if q in player_stats[p]['solved']: continue

            if v == "ACCEPTED":
                player_stats[p]['solved'].add(q)
            else:
                player_stats[p]['wrongs_per_q'][q] += 1

    with open(LEADERBOARD_FILE, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(["Rank", "Player", "Solved Count", "Total Wrong Attempts", "Solved List"])
        
        leaderboard_data = []
        for p, data in player_stats.items():
            solved_count = len(data['solved'])
            total_wrongs = sum(data['wrongs_per_q'].values())
            solved_list = " ".join(sorted(list(data['solved'])))
            leaderboard_data.append((p, solved_count, total_wrongs, solved_list))

        leaderboard_data.sort(key=lambda x: (-x[1], x[2]))

        rank = 1
        for row in leaderboard_data:
            writer.writerow([rank, row[0], row[1], row[2], row[3]])
            rank += 1
        f.flush()
        os.fsync(f.fileno())

def handle_client(conn, addr):
    unique_dir = None
    try:
        data = conn.recv(1024*1024).decode('utf-8')
        if not data: return
        req = json.loads(data)
        
        # Get IP from request, fallback to socket address if missing
        player, q_id, ext, code = req['name'], req['q_id'], req['ext'], req['code']
        client_ip = req.get('ip', addr[0]) 
        
        print(f"[*] Submission: {player} ({client_ip}) -> {q_id}")

        timestamp_str = datetime.now().strftime("%Y%m%d%H%M%S")
        unique_dir = os.path.join(TEMP_DIR, f"{player}_{q_id}_{timestamp_str}")
        os.makedirs(unique_dir, exist_ok=True)

        filename = "main.py"
        if ext == 'java': filename = f"{get_java_class_name(code)}.java"
        elif ext == 'c': filename = "solution.c"
        elif ext == 'cpp': filename = "solution.cpp"
        elif ext == 'py': filename = "solution.py"

        with open(os.path.join(unique_dir, filename), 'w') as f:
            f.write(code)

        input_path = os.path.join(PROBLEMS_DIR, q_id, "input.txt")
        ans_path = os.path.join(PROBLEMS_DIR, q_id, "ans.txt")
        
        verdict = "judging..."
        if not os.path.exists(input_path):
            verdict = "INVALID_QUESTION_ID"
        else:
            output, success, status_msg = compile_and_run(unique_dir, filename, input_path, ext)
            if not success:
                verdict = status_msg
            else:
                with open(ans_path, 'r') as f:
                    expected = f.read().strip()
                if output.strip() == expected:
                    verdict = "ACCEPTED"
                else:
                    verdict = "WRONG_ANSWER"

        # Log to History with Client IP
        with open(HISTORY_FILE, 'a', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([
                datetime.now().strftime("%H:%M:%S"), 
                player, 
                q_id, 
                verdict, 
                len(code), 
                ext, 
                client_ip # <--- LOGGED HERE
            ])
            f.flush()
            os.fsync(f.fileno())

        update_leaderboard()
        conn.send(f"Result: {verdict}".encode())
        print(f"    -> {verdict}")

    except Exception as e:
        print(f"Server Error: {e}")
        conn.send(b"SERVER_ERROR")
    finally:
        if unique_dir and os.path.exists(unique_dir):
            shutil.rmtree(unique_dir, ignore_errors=True)
        conn.close()

def start_server():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind((HOST, PORT))
    server.listen(10)
    print(f"[*] Judge Server Running on {HOST}:{PORT}")
    
    while True:
        conn, addr = server.accept()
        threading.Thread(target=handle_client, args=(conn, addr)).start()

if __name__ == "__main__":
    start_server()