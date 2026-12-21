"""Self-test for humanizer skill integrity, AI-tell linter, and fact-preservation QA."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
from humanizer_lint import audit_rhythm, lint_text, score_naturalness, verify_fact_preservation  # noqa: E402


def verify_sha256() -> list[str]:
    sha_file = ROOT / "SHA256.json"
    if not sha_file.is_file():
        return ["missing_SHA256.json"]
    expected = json.loads(sha_file.read_text(encoding="utf-8"))
    errors: list[str] = []
    actual_rel = set()
    for p in ROOT.rglob("*"):
        if "__pycache__" in p.parts:
            continue
        rel = p.relative_to(ROOT).as_posix()
        if rel == "SHA256.json":
            continue
        if p.is_symlink():
            errors.append(f"symlink:{rel}")
            continue
        if p.is_file():
            actual_rel.add(rel)
            if rel not in expected:
                errors.append(f"untracked:{rel}")
    for rel, digest in expected.items():
        p = ROOT / rel
        if p.is_symlink():
            errors.append(f"symlink:{rel}")
        elif not p.is_file():
            errors.append(f"missing:{rel}")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            errors.append(f"mismatch:{rel}")
    return errors


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Self-test for humanizer skill.")
    ap.add_argument("--fast", action="store_true", help="Run fast smoke checks (SHA256 + core lint).")
    ap.add_argument("--full", action="store_true", help="Run full regression suite (default).")
    args = ap.parse_args(argv)
    assert (ROOT / "SKILL.md").is_file(), "SKILL.md missing"
    assert (ROOT / "references/patterns.md").is_file(), "references/patterns.md missing"
    assert (ROOT / "references/all-ai-filter.md").is_file(), "references/all-ai-filter.md missing"

    sha_errs = verify_sha256()
    assert not sha_errs, f"SHA256 errors: {sha_errs}"

    clean = lint_text("The server restarted at 04:00 UTC after the memory limit was reached.")
    assert clean["status"] == "PASS" and clean["tell_count"] == 0 and clean["execution_authorized"] is False

    if args.fast:
        print(json.dumps({"skill": "humanizer", "status": "PASS", "mode": "fast", "checks": 3}, ensure_ascii=False))
        return 0

    noisy = lint_text("Let's dive in and delve into this pivotal tapestry. في عالمنا المعاصر يُعد ذلك ركيزة أساسية.")
    assert noisy["status"] == "WARN" and noisy["tell_count"] >= 4

    zwsp = lint_text("Let's di\u200bve in and del\u200bve into this pi\u200bvotal ta\u200bpestry.")
    assert zwsp["status"] == "WARN" and zwsp["tell_count"] >= 3

    bold_out = lint_text("- **Summary**: Test item.\nويُعدّ هذا من أبرز المشاريع.")
    assert bold_out["status"] == "WARN" and bold_out["tell_count"] >= 2

    active_ar = lint_text("يعد هذا الفريق تقريراً مالياً شاملاً للشركة.")
    assert active_ar["status"] == "PASS" and active_ar["tell_count"] == 0, f"FP on active Arabic verb: {active_ar}"

    diac_ar = lint_text("في عالم اليوم المتسارع، يُعدّ هذا النهج محوريّاً ولافتاً للنظر في ظل التطورات.")
    assert diac_ar["status"] == "WARN" and diac_ar["tell_count"] >= 3, f"FN on diacritized Arabic cliché: {diac_ar}"

    cliche_ar = lint_text("بلا شك، يمثل هذا التطور خطوة محورية نحو مستقبل مشرق. من الجدير بالذكر أنه مهم.")
    assert cliche_ar["status"] == "WARN" and cliche_ar["tell_count"] >= 4, f"FN on Arabic AI cliché: {cliche_ar}"

    bad = lint_text(123)  # type: ignore[arg-type]
    assert bad["status"] == "FAIL" and bad["execution_authorized"] is False

    # v2.3.0: fact preservation check
    fp_ok = verify_fact_preservation(
        "بلغت التكلفة ١٢٥٠ ديناراً في 2026-05-01 عبر https://example.com.",
        "وصلت التكلفة إلى 1250 ديناراً بتاريخ 2026-05-01 على https://example.com.",
    )
    assert fp_ok["status"] == "PASS" and not fp_ok["missing_tokens"] and not fp_ok["added_tokens"], f"FP failed: {fp_ok}"

    fp_drop = verify_fact_preservation("Budget is 4500 KWD due 2026-06-15.", "Budget is 4200 KWD.")
    assert fp_drop["status"] == "WARN" and "4500" in fp_drop["missing_tokens"] and "2026-06-15" in fp_drop["missing_tokens"], f"Drop not caught: {fp_drop}"

    # CLI --compare + --compact + --summary check
    with tempfile.TemporaryDirectory() as td:
        b_p = Path(td) / "before.md"
        a_p = Path(td) / "after.md"
        b_p.write_text("في عالمنا المعاصر، التكلفة 500 دينار.", encoding="utf-8")
        a_p.write_text("التكلفة 500 دينار.", encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), str(b_p), "--compare", str(a_p), "--compact"],
            capture_output=True, text=True, check=False,
        )
        assert proc.returncode == 0, f"CLI --compare failed: {proc.stdout} {proc.stderr}"
        out = json.loads(proc.stdout.strip())
        assert out["status"] == "PASS" and out["execution_authorized"] is False
        assert out["score_delta"] > 0 and out["naturalness_after"]["score"] == 100, out

        proc_sum = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), str(b_p), "--compare", str(a_p), "--summary"],
            capture_output=True, text=True, check=False,
        )
        assert proc_sum.returncode == 0 and "Compare Status: PASS" in proc_sum.stdout, proc_sum.stdout

    # v2.4.0: sentence-rhythm & burstiness checks
    mono = audit_rhythm("بدأ الفريق العمل. بدأ الفريق الفحص. بدأ الفريق النشر. بدأ الفريق التقييم.")
    assert mono["status"] == "WARN" and mono["monotone_rhythm"] is True and mono["repeated_starter_runs"] >= 1, mono
    varied = audit_rhythm("أنجزنا التقرير صباحاً. ثم راجعنا الأرقام المالية في ثلاث صفحات مفصلة قبل الاجتماع، واتفقنا على الإطلاق غداً.")
    assert varied["status"] == "PASS" and varied["monotone_rhythm"] is False, varied
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "mono.txt"
        rp.write_text("The team built it. The team tested it. The team shipped it. The team logged it.", encoding="utf-8")
        p_rh = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), str(rp), "--rhythm-only", "--compact"],
            capture_output=True, text=True, check=False,
        )
        assert p_rh.returncode == 1 and json.loads(p_rh.stdout.strip())["monotone_rhythm"] is True, p_rh.stdout

    # v2.5.0: naturalness scoring checks
    sc_good = score_naturalness(lint_text("أنجز الفريق التقرير المالي وسلمه للإدارة صباحاً."), varied)
    assert sc_good["score"] == 100 and sc_good["grade"] == "A", sc_good
    sc_bad = score_naturalness(cliche_ar, mono)
    assert sc_bad["score"] < 60 and sc_bad["grade"] == "D", sc_bad

    # v2.6.0: P0/P1 security & fact/rhythm regression checks
    assert verify_fact_preservation("Fee 500 KWD.", "Fee 500 USD.")["status"] == "WARN"
    assert verify_fact_preservation("Loss -500 KWD.", "Profit 500 KWD.")["status"] == "WARN"
    assert verify_fact_preservation("Total 1,500 KWD.", "Total 1500 KWD.")["status"] == "PASS"
    assert verify_fact_preservation("الرسوم ١٢٫٥٠ دينار.", "الرسوم 12.50 دينار.")["status"] == "PASS"
    assert audit_rhythm("Version 3.14.159 released by Dr. Smith at 10.5 seconds.")["sentence_count"] == 1
    assert audit_rhythm("Short intro.\n```python\nx = 1.\ny = 2.\nz = 3.\nw = 4.\n```\n")["sentence_count"] == 1
    assert lint_text("Let's di<!--x-->ve in and del<!--y-->ve into this pivotal tapestry.")["tell_count"] >= 4

    # v3.0.0 - v3.9.0 regressions
    rh_diac = audit_rhythm("كَتَبَ الفَرِيقُ التَّقْرِيرَ.")
    assert rh_diac["avg_words"] == 3.0, f"Diacritics inflated word count: {rh_diac}"
    ar_v3 = lint_text("انطلاقاً من هذا، يسلط الضوء على التحديات والصعوبات لتحقيق طفرة نوعية.")
    assert ar_v3["status"] == "WARN" and ar_v3["tell_count"] >= 3, ar_v3
    assert all("severity" in t and "hint" in t and "lines" in t for t in ar_v3["tells"]), ar_v3
    en_v3 = lint_text("When it comes to strategy, we leverage a holistic paradigm.")
    assert en_v3["status"] == "WARN" and en_v3["tell_count"] >= 3, en_v3

    ar_conj = audit_rhythm("بدأ الفريق العمل. وبدأ الفريق الفحص. فبدأ الفريق النشر.")
    assert ar_conj["repeated_starter_runs"] >= 1 and ar_conj["monotone_rhythm"] is True, ar_conj
    ar_punct = lint_text("أرسلنا التقرير صباحا, هل وصلكم?")
    assert any(t["pattern"] == "ar_punctuation_tells" for t in ar_punct["tells"]), ar_punct
    assert lint_text("في عالمنا المعاصر، هذا مهم.", lang="en")["tell_count"] == 0
    assert lint_text("Let's dive into this pivotal tapestry.", lang="ar")["tell_count"] == 0

    dec = lint_text("## 🚀 Launch Plan\nBody.\n---\nNext.\n---\nMore.\n---\nEnd.")
    pats = {t["pattern"] for t in dec["tells"]}
    assert "decorative_headings" in pats and "excess_hr_dividers" in pats, dec
    assert verify_fact_preservation("Run `--compare` now.", "Run `--check` now.")["status"] == "WARN"
    assert verify_fact_preservation("قال المدير «الالتزام بالموعد أولوية».", "أكد المدير «الالتزام بالموعد أولوية».")["status"] == "PASS"
    assert verify_fact_preservation("قال المدير «الالتزام بالموعد أولوية».", "قال المدير الالتزام بالموعد أولوية.")["status"] == "WARN"

    tbl_rhy = audit_rhythm("Summary sentence.\n| Item | Cost |\n| --- | --- |\n| A | 10 |\n| B | 20 |\n")
    assert tbl_rhy["sentence_count"] == 1, tbl_rhy
    sq = lint_text("It is important to note that this could potentially fail.")
    assert any(t["pattern"] == "stacked_qualifiers" for t in sq["tells"]), sq
    awp = lint_text("تم القيام بمراجعة الحسابات، ويتم العمل على إعداد التقرير.")
    assert any(t["pattern"] == "ar_weak_periphrasis" for t in awp["tells"]), awp
    prio = lint_text("أرسلنا التقرير, في عالمنا المعاصر يُعد هذا ركيزة أساسية.")
    assert prio["top_fixes"] and prio["top_fixes"][0]["severity"] == "high", prio["top_fixes"]

    assert lint_text("التقرير جاهز.")["detected_lang"] == "ar"
    assert lint_text("The report is ready.")["detected_lang"] == "en"
    assert lint_text("أرسلنا التقرير صباحاً and updated the server logs.")["detected_lang"] == "mixed"
    fem_ar = lint_text("تلعب التقنية دوراً محورياً وتسلط الضوء على الحلول.")
    assert any(t["pattern"] == "ar_calque_cliche" and t["count"] == 2 for t in fem_ar["tells"]), fem_ar
    en_v4 = lint_text("Security is paramount across this multifaceted, ever-evolving system.")
    assert en_v4["tell_count"] >= 3, en_v4
    assert varied["short_sentences"] >= 1 and varied["long_sentences"] == 0, varied

    pas = lint_text("Data is stored here. Logs are processed nightly. Reports are generated weekly.")
    assert any(t["pattern"] == "passive_cluster" for t in pas["tells"]), pas
    wall = audit_rhythm(" ".join(["word"] * 130) + ".\n\nShort second paragraph.")
    assert wall["paragraph_count"] == 2 and wall["long_paragraphs"] == 1 and wall["reading_time_sec"] >= 35, wall
    ar_v5 = lint_text("وفي هذا الإطار، نفتح آفاقاً جديدة نحو تحول جذري.")
    assert ar_v5["tell_count"] >= 2, ar_v5

    tri = lint_text("نركز على الكفاءة والفعالية والجودة في العمل.")
    assert any(t["pattern"] == "ar_triad_cliche" for t in tri["tells"]), tri
    p_sum = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--summary"],
        input="في عالمنا المعاصر، هذا مهم.", capture_output=True, text=True, check=False,
    )
    assert p_sum.returncode == 1 and "Status: WARN | Score:" in p_sum.stdout, p_sum.stdout

    ar_v7 = lint_text("في عصرنا الحالي، والجدير بالذكر أن النتائج جاهزة.")
    assert ar_v7["tell_count"] >= 2, ar_v7

    bq = lint_text("> Let's dive into this pivotal tapestry.\n> في عالمنا المعاصر.\nالتقرير جاهز.")
    assert bq["tell_count"] == 0, bq
    ar_v8 = lint_text("يسهم بشكل كبير في النتائج ويفتح الباب أمام الشراكات ويضع حجر الأساس.")
    assert ar_v8["tell_count"] >= 3, ar_v8
    en_v8 = lint_text("This transformative next-generation tool will revolutionize workflows.")
    assert en_v8["tell_count"] >= 3, en_v8

    fm = "---\ntitle: pivotal tapestry\n---\nThe server restarted cleanly."
    assert lint_text(fm)["tell_count"] == 0 and audit_rhythm(fm)["sentence_count"] == 1
    p_fu = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--fail-under", "95", "--compact"],
        input="The report serves as a guide.", capture_output=True, text=True, check=False,
    )
    assert p_fu.returncode == 0, p_fu.stdout
    ar_v9 = lint_text("يشكل علامة فارقة ويمثل إضافة نوعية للمشروع.")
    assert ar_v9["tell_count"] >= 2, ar_v9

    # v4.0.0 - v5.2.0 regressions
    inf = lint_text("The release marks a pivotal moment and the future looks bright.")
    assert any(t["pattern"] == "inflated_significance" and t["count"] == 2 for t in inf["tells"]), inf
    ar_v10 = lint_text("على الرغم من كل التحديات، نتجه نحو مستقبل واعد.")
    assert ar_v10["tell_count"] >= 2, ar_v10
    p_ver = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--version"],
        capture_output=True, text=True, check=False,
    )
    assert p_ver.returncode == 0 and "7.0.0" in p_ver.stdout, p_ver.stdout

    assert verify_fact_preservation("See report [1.2.3] and note [^1].", "Check report [1.2.3] and note [^1].")["status"] == "PASS"
    assert verify_fact_preservation("See report [1.2.3].", "See report 1.2.3.")["status"] == "WARN"
    bq_rhy = audit_rhythm("> Quoted line one. Quoted line two.\n---\nActual sentence here.")
    assert bq_rhy["sentence_count"] == 1, bq_rhy
    tf_en = lint_text("That being said, moving forward we will ship faster.")
    assert any(t["pattern"] == "transition_filler" and t["count"] == 2 for t in tf_en["tells"]), tf_en
    ar_v11 = lint_text("ويُعتبر هذا المشروع من أبرز المبادرات، ومن الأهمية بمكان متابعته.")
    assert ar_v11["tell_count"] >= 2, ar_v11

    hd_rhy = audit_rhythm("## Executive Overview\n### Next Steps\nThe server restarted cleanly at 04:00 UTC.")
    assert hd_rhy["sentence_count"] == 1, hd_rhy
    ar_bl = lint_text("- **الميزة الأولى:** سرعة التنفيذ.", lang="ar")
    assert any(t["pattern"] == "bold_label_list" for t in ar_bl["tells"]), ar_bl
    ar_va = lint_text("يرى الخبراء أن الخطة ناجحة وتشير الدراسات إلى تحسن الأداء.")
    assert any(t["pattern"] == "ar_vague_attribution" and t["count"] == 2 for t in ar_va["tells"]), ar_va
    wf = lint_text("We restarted the node in order to recover at this point in time.")
    assert any(t["pattern"] == "wordy_filler" and t["count"] == 2 for t in wf["tells"]), wf

    rw = lint_text("The server restarted في في 04:00 UTC after the the limit.")
    assert any(t["pattern"] == "repeated_word" and t["count"] == 2 for t in rw["tells"]), rw
    assert verify_fact_preservation("ارتفعت المبيعات ٪١٥ هذا العام.", "ارتفعت المبيعات 15% هذا العام.")["status"] == "PASS"
    assert verify_fact_preservation("ارتفعت المبيعات ٪١٥ هذا العام.", "ارتفعت المبيعات 15 هذا العام.")["status"] == "WARN"
    ar_v13 = lint_text("يشهد تطوراً متسارعاً على نحو غير مسبوق في عصر الرقمنة.")
    assert any(t["pattern"] == "ar_inflated_noun" and t["count"] >= 3 for t in ar_v13["tells"]), ar_v13

    assert verify_fact_preservation("Restarted at 04:00 UTC.", "Restarted at 00:04 UTC.")["status"] == "WARN"
    assert lint_text("The report serves as a guide.", ignore_patterns={"avoiding_is_are"})["status"] == "PASS"
    p_ig = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--ignore-pattern", "avoiding_is_are", "--compact"],
        input="The report serves as a guide.", capture_output=True, text=True, check=False,
    )
    assert p_ig.returncode == 0, p_ig.stdout
    ar_v14 = lint_text("دون أدنى شك، يُعد بمثابة إنجاز، ولا يمكن إنكار أن الخطة نجحت.")
    assert ar_v14["tell_count"] >= 3, ar_v14

    p_lp = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--list-patterns", "--compact"],
        capture_output=True, text=True, check=False,
    )
    lp_out = json.loads(p_lp.stdout.strip())
    assert p_lp.returncode == 0 and lp_out["count"] >= 40 and "academic" in lp_out["profiles"], p_lp.stdout
    em = lint_text("I hope this email finds you well. Do not hesitate to reach out.")
    assert any(t["pattern"] == "email_cliche" and t["count"] == 2 for t in em["tells"]), em
    ar_em = lint_text("آمل أن يصلك بريدي هذا بخير، ولا تتردد في التواصل معنا.")
    assert any(t["pattern"] == "ar_email_cliche" and t["count"] == 2 for t in ar_em["tells"]), ar_em
    assert verify_fact_preservation("See [Guide](docs/guide.md).", "Read [Guide](docs/old.md).")["status"] == "WARN"

    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "clean.md").write_text("The server restarted cleanly at 04:00 UTC.", encoding="utf-8")
        (Path(td) / "noisy.txt").write_text("Absolutely! Let's dive into this pivotal tapestry.", encoding="utf-8")
        p_dir = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--dir", td, "--compact"],
            capture_output=True, text=True, check=False,
        )
        d_out = json.loads(p_dir.stdout.strip())
        assert p_dir.returncode == 1 and d_out["file_count"] == 2 and d_out["status"] == "WARN", d_out
    ar_semi = lint_text("أرسلنا التقرير؛ والنسخة جاهزة; هل نعتمدها؟")
    assert any(t["pattern"] == "ar_punctuation_tells" and t["count"] == 1 for t in ar_semi["tells"]), ar_semi
    cw = lint_text("Of course! Here is the summary.")
    assert any(t["pattern"] == "chatbot_wrapper" for t in cw["tells"]), cw

    assert lint_text("The report serves as a guide.", min_severity="medium")["status"] == "PASS"
    assert verify_fact_preservation("Cost is $500.", "Cost is €500.")["status"] == "WARN"
    ar_tc = lint_text("يمكن القول أن الخطة جاهزة، ومن المهم أن ندرك أن التنفيذ بدأ.")
    assert any(t["pattern"] == "ar_throat_clearing" and t["count"] == 2 for t in ar_tc["tells"]), ar_tc
    syc = lint_text("You're absolutely right! That's a great point.")
    assert any(t["pattern"] == "chatbot_wrapper" for t in syc["tells"]), syc

    assert verify_fact_preservation("Upgraded to v4.8.0.", "Upgraded to v4.0.8.")["status"] == "WARN"
    sc_wall = score_naturalness({"tells": [], "tell_count": 0}, wall)
    assert sc_wall["score"] == 95 and sc_wall["long_paragraphs"] == 1, sc_wall
    ar_vs = lint_text("نعمل في شتى المجالات على الصعيدين المحلي والعالمي.")
    assert any(t["pattern"] == "ar_vague_scope" and t["count"] == 2 for t in ar_vs["tells"]), ar_vs
    sl = lint_text("This state-of-the-art, world-class platform offers unprecedented speed.")
    assert any(t["pattern"] == "sales_language" and t["count"] == 3 for t in sl["tells"]), sl

    assert out["tells_before"] >= 1 and out["tells_removed"] >= 1, out
    ar_by = lint_text("تم تنفيذ الخطة من قبل الفريق أمس.")
    assert any(t["pattern"] == "ar_weak_periphrasis" for t in ar_by["tells"]), ar_by
    en_sr = lint_text("In light of the above, it is worth mentioning the fix.")
    assert any(t["pattern"] == "staged_runup" and t["count"] == 2 for t in en_sr["tells"]), en_sr

    strict_txt = "First clause — second — third."
    assert lint_text(strict_txt, strict=False)["tell_count"] == 0
    assert lint_text(strict_txt, strict=True)["tell_count"] == 2
    p_st = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--strict", "--compact"],
        input=strict_txt, capture_output=True, text=True, check=False,
    )
    assert p_st.returncode == 1, p_st.stdout
    ar_v50 = lint_text("سننفذ العمل على أكمل وجه وبأعلى معايير الجودة.")
    assert any(t["pattern"] == "ar_inflated_noun" and t["count"] == 2 for t in ar_v50["tells"]), ar_v50

    p_md = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--markdown"],
        input="The server restarted cleanly.", capture_output=True, text=True, check=False,
    )
    assert p_md.returncode == 0 and "### Humanizer Lint Report (PASS)" in p_md.stdout, p_md.stdout
    assert verify_fact_preservation("Growth was 15 %.", "Growth was 15%.")["status"] == "PASS"
    ar_v51 = lint_text("في إطار الجهود المبذولة، نعمل بما يضمن تحقيق الهدف.")
    assert any(t["pattern"] == "ar_meta_filler" and t["count"] == 2 for t in ar_v51["tells"]), ar_v51
    en_v51 = lint_text("We navigate the complexities and cultivate habits that resonate with users.")
    assert any(t["pattern"] == "ai_stock_vocab" and t["count"] == 3 for t in en_v51["tells"]), en_v51

    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "ok.md").write_text("The server restarted cleanly.", encoding="utf-8")
        p_dmd = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--dir", td, "--markdown"],
            capture_output=True, text=True, check=False,
        )
        assert p_dmd.returncode == 0 and "### Humanizer Directory Report (PASS)" in p_dmd.stdout, p_dmd.stdout
    ex = lint_text("Launch is ready!!")
    assert any(t["pattern"] == "excess_exclamation" for t in ex["tells"]), ex
    assert verify_fact_preservation("Email Info@Example.com.", "Email info@example.com.")["status"] == "PASS"
    ar_v52 = lint_text("يسعى جاهداً إلى الحل، ويشكل خطوة مهمة نحو النجاح.")
    assert any(t["pattern"] == "ar_meta_filler" and t["count"] == 2 for t in ar_v52["tells"]), ar_v52

    # v5.3.0: domain profiles, false_agency, academic_boilerplate, tutorial_scaffolding, ar_social_slop, TTR
    fa = lint_text("The data tells us the server failed and the decision emerges naturally.")
    assert any(t["pattern"] == "false_agency" and t["count"] == 2 for t in fa["tells"]), fa

    acad_txt = "Data is stored here. Logs are processed nightly. Reports are generated weekly. To the best of our knowledge, studies show gains."
    acad_res = lint_text(acad_txt, profile="academic")
    acad_pats = {t["pattern"]: t["severity"] for t in acad_res["tells"]}
    assert "passive_cluster" not in acad_pats, acad_res
    assert acad_pats.get("academic_boilerplate") == "high" and acad_pats.get("borrowed_authority") == "high", acad_res

    mkt_res = lint_text("- **Speed:** Launches in 2 seconds.", profile="marketing")
    assert mkt_res["status"] == "PASS" and mkt_res["tell_count"] == 0, mkt_res

    docs_res = lint_text("- **Step 1:** Run build.\nIn this guide, we will explore caching.", profile="docs")
    docs_pats = {t["pattern"]: t["severity"] for t in docs_res["tells"]}
    assert "bold_label_list" not in docs_pats and docs_pats.get("tutorial_scaffolding") == "high", docs_res

    soc_res = lint_text("السر يكمن في البساطة، والبيانات تخبرنا بالنتيجة ببساطة شديدة.", profile="social")
    assert any(t["pattern"] == "ar_social_slop" and t["severity"] == "high" and t["count"] == 3 for t in soc_res["tells"]), soc_res

    p_prof = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "humanizer_lint.py"), "--stdin", "--profile", "marketing", "--compact"],
        input="- **Speed:** Launches in 2 seconds.", capture_output=True, text=True, check=False,
    )
    assert p_prof.returncode == 0 and json.loads(p_prof.stdout.strip())["profile"] == "marketing", p_prof.stdout

    assert 0.0 < varied["ttr"] <= 1.0, varied

    print(json.dumps({"skill": "humanizer", "status": "PASS", "checks": 124}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
