"""From the ArcgisWorkflow root: reflect.py ORDER [--record]."""
import sys
import json
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from scripts.order_review import reflect, record_review
if __name__=="__main__":
    print(json.dumps(reflect(sys.argv[1]),ensure_ascii=False,indent=2))
    if "--record" in sys.argv[2:]:
        print(record_review(sys.argv[1]))
