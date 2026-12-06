"""隐私检查：整个公开仓库必须通过；各类敏感内容必须被查出来；正常的规则文字和行情数据不能误报。

测试里的"敏感样例"都是拼接出来的假数据，文件本身不含任何能被查出的字面内容。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import privacy_check as pc  # noqa: E402


def kinds(text):
    return {name for _, name in pc.scan_text(text)}


def test_whole_repo_passes():
    assert pc.scan(pc.tracked_files()) == []


def test_sensitive_content_is_caught():
    dash = "-" * 5
    samples = {
        "密钥：私钥文件头": dash + "BEGIN RSA " + "PRIVATE KEY" + dash,
        "密钥：接口 id/key/token 赋值": "tiger" + "_id = " + "20150" + "8273641abc9",
        "账户：号码": "账" + "户：" + "51" + "2034987",
        "账户：银行卡式号码": " ".join(["4111", "1111", "1111", "1111"]),
        "财产持仓：带数值的字段": "持仓" + "市值：" + "$" + "152,300",
        "身份：电话号码": "+61 " + "412 345 678",
        "身份：证件号码": "pass" + "port no: " + "PA" + "1234567",
        "身份：电脑名称": "DESK" + "TOP-" + "AB12CD3",
        "身份：Claude 用户编号": "u" + "_" + "Ab3" * 8,
        "身份：邮箱": "someone" + "@" + "gmail.com",
    }
    for want, text in samples.items():
        assert want in kinds(text), (want, kinds(text))
    # 英文字段名、JSON 写法
    assert "财产持仓：带数值的字段" in kinds('"net_' + 'liquidation": 98000.5')
    assert "财产持仓：带数值的字段" in kinds('"market' + '_value": 12000')


def test_normal_text_is_not_flagged():
    ok = [
        "总敞口上限是持仓市值占账户净资产的比例，超过上限的部分不能用融资",
        "SPY 近 20 日净流入占净资产 +0.17%（+1.36bn）",
        "FRED_API_KEY=... python -m monitor.run",
        'url = f"https://api.stlouisfed.org/fred/series/observations?series_id={sid}&api_key={key}"',
        "Co-Authored-By: Claude <noreply@anthropic.com>",
        "41898282+github-actions[bot]@users.noreply.github.com",
        "2026-12-03,7405.98,0.0412345678,650123456789.5,1796404479124",
        "数据日期 2026-12-03　σ = 1.161%　以前收 7405.98 为基准",
        "CFTC 持仓（上网取）；融资余额同比",
    ]
    for text in ok:
        assert kinds(text) == set(), (text, kinds(text))


def test_bad_file_names(tmp_path):
    for name in ("tiger_openapi_config.properties", "id_rsa.pem", ".env"):
        p = tmp_path / name
        p.write_text("x", encoding="utf-8")
        assert pc.scan([p]), name


def test_command_line_exit_codes(tmp_path):
    good = tmp_path / "good.txt"
    good.write_text("市场状态 趋势转换", encoding="utf-8")
    bad = tmp_path / "bad.txt"
    bad.write_text("可用" + "资金: 30000", encoding="utf-8")
    run = lambda p: subprocess.run([sys.executable, str(ROOT / "tools" / "privacy_check.py"), str(p)],
                                   capture_output=True, text=True)
    assert run(good).returncode == 0
    r = run(bad)
    assert r.returncode == 1 and "30000" not in r.stdout       # 输出里不打印命中的值


def test_push_helper_refuses_sensitive_files(tmp_path):
    """备份脚本共用的推送：暂存区里有敏感内容时不提交、不推送，也不把内容写进返回的说明。"""
    from gitpush import commit_and_push

    def run(cwd, *args):
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    origin, b = tmp_path / "origin.git", tmp_path / "b"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True, capture_output=True)
    for k, v in (("user.name", "t"), ("user.email", "t@example.com")):
        run(b, "config", k, v)
    (b / "ok.txt").write_text("市场状态 趋势转换\n", encoding="utf-8")
    run(b, "add", ".")
    assert commit_and_push(b, "ok") == (True, "pushed")
    (b / "note.txt").write_text("现金" + "余额: 88000\n", encoding="utf-8")
    run(b, "add", ".")
    ok, msg = commit_and_push(b, "leak")
    assert ok is False and "隐私检查未通过" in msg and "88000" not in msg
    assert run(origin, "log", "--format=%s", "main").splitlines() == ["ok"]
