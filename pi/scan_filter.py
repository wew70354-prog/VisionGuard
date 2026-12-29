"""光達資料前處理：時間中位數濾波。

每個角度取最近 window 圈的中位數，濾掉單圈的距離跳動與隨機掉點（0 = 無效）。
- 無效值不參與排序；有效圈數不到 min_valid（預設過半）才輸出 0，所以單圈掉點會被補回。
- 有效值是偶數個時取「較近」的那個，寧可把障礙物看近一點，不會在前景與背景之間生出不存在的點。
- 代價是延遲：window=3 時，移動物體的邊緣大約晚 1 圈（約 100 ms）才跟上。
"""

from collections import deque


class TemporalMedianFilter:
    def __init__(self, window=3, min_valid=None):
        if window < 1:
            raise ValueError("window 至少為 1")
        self.window = window
        self.min_valid = min_valid if min_valid is not None else window // 2 + 1
        self._history = deque(maxlen=window)

    def reset(self):
        self._history.clear()

    def __call__(self, ranges):
        if self.window == 1:
            return list(ranges)
        if self._history and len(self._history[0]) != len(ranges):
            self._history.clear()  # 點數變了（換光達）就重新累積
        self._history.append(list(ranges))
        need = min(self.min_valid, len(self._history))  # 剛啟動、圈數還不夠時放寬
        out = []
        for column in zip(*self._history):
            valid = sorted(r for r in column if r > 0)
            out.append(valid[(len(valid) - 1) // 2] if len(valid) >= need else 0)
        return out
