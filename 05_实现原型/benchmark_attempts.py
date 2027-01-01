"""Run in each checkout in a fresh interpreter. No network or model calls."""
import json
import statistics
import time

from services.idempotency import begin_attempt, attempt_status


def main():
    previous = 0
    for n in (100, 1000, 5000):
        for i in range(previous, n):
            assert begin_attempt("learner", str(i))
        previous = n
        samples = []
        for _ in range(7):
            start = time.perf_counter_ns()
            for i in range(500):
                assert attempt_status("learner", str(i % n)) == "processing"
            samples.append(round((time.perf_counter_ns() - start)/500/1000, 3))
        print(json.dumps({"entries": n, "median_us": statistics.median(samples), "samples_us": samples}))


if __name__ == "__main__":
    main()
