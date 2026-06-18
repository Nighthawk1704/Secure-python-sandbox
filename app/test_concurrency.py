import urllib.request
import urllib.error
import threading
from collections import Counter

def make_req():
    req = urllib.request.Request(
        "http://localhost:8000/run", 
        method="POST", 
        data=b'{"code":"import time; time.sleep(3)"}', 
        headers={'Content-Type': 'application/json'}
    )
    try:
        urllib.request.urlopen(req)
        return 200
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return str(e)

def run_test():
    print("Sending 50 concurrent requests...")
    results = []
    threads = []
    
    def worker():
        results.append(make_req())
        
    for _ in range(50):
        t = threading.Thread(target=worker)
        t.start()
        threads.append(t)
        
    for t in threads:
        t.join()
        
    print("Results (Status Code -> Count):")
    for status, count in Counter(results).items():
        print(f"HTTP {status}: {count} requests")

if __name__ == "__main__":
    run_test()
