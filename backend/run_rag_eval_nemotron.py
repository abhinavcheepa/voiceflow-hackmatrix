import sys, run_rag_eval
if __name__ == "__main__":
    raise SystemExit(run_rag_eval.main(["--model", "nvidia/nemotron-3.5-lightning-30b-a3b", *sys.argv[1:]]))
