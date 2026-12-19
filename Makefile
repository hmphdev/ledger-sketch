# short targets — nothing here needs typing out on a stream
all:     ; @python3 scenarios.py
naive:   ; @python3 scenarios.py naive
guarded: ; @python3 scenarios.py guarded
happy:   ; @python3 scenarios.py happy
test:    ; @python3 scenarios.py 2>&1 | grep -c '^\[ok '   # 4 expected
clean:   ; @rm -rf __pycache__
.PHONY: all naive guarded happy test clean
