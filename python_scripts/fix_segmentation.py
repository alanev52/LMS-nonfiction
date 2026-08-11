#!/usr/bin/env python3
"""
Auto-detect and fix sentence segmentation issues in CoNLL-U files.

USAGE
-----
    python fix_segmentation.py input_path [output_path]

If output path is omitted the result is written to <input>_fixed.conllu.

WHAT IS DETECTED
----------------
1. SPLIT  — a sentence contains a mid-sentence period (or ! ? ) that is
            followed by a token starting with an uppercase letter or an opening
            quote.  Every such boundary triggers a split.
            One or several separate sentences inside (), []. => (sent1 + sent2)

2. MERGE  — a sentence is complete only when its last (or last but one) token is a genuine
            terminal punctuation mark ( .  !  ? ).  Any other ending
            (preposition, noun, abbreviation like "D.", colon, comma, …)
            triggers a merge with the next sentence, regardless of whether
            the continuation starts with upper- or lowercase.

SENT-ID NAMING
--------------
    Split  : "42"       →  "42_1",   "42_2"   (further parts: "_3", …)
    Merge  : "41"+"42"  →  "41_42"
    Rules compose: if "42_1" later merges with "42_2" the result is "42_1_42_2"

HEAD / DEPREL AFTER RESTRUCTURING
----------------------------------
    Token IDs are remapped automatically.
    If a HEAD points outside the new sentence boundary it is reset to 0 and
    A summary of every change is printed to log.txt
"""

import re
import sys
import os
from datetime import datetime


# ── punctuation sets ──────────────────────────────────────────────────────────

TERMINAL_PUNCT  = {'.', '!', '?','...', '....','.....'}
BRACKET_PAIRS = {
    '[': ']',
    '{': '}',
    '(': ')', 
    '⎱':'⎰'
}
OPEN_BRACKETS  = set(BRACKET_PAIRS.keys())
CLOSE_BRACKETS = set(BRACKET_PAIRS.values())

PREPOSITIONS = {"i", "med", "för", "av", "af", "till", "på", 
                "om", "utan", "under", "mot", "från"}

"""
unicode CLITICS: '’':\u2019; '^':\u005e; "'":\u0027
"""

CLITICS = {'\u2019', '\u005e', '\u0027'}

INITIAL_RE = re.compile(r'^[A-ZÅÄÖ]\.$')

""" 
unicode QM: '»':\u00bb,'=':\u003d, '¯':\u00af, '”':\u201d, "'":\u0027, '‘':\u2018
            '“':\u201c, '„':\u201e, '«':\u00ab, '~':\u007e, '"':\u0022 ,'’':'\u2019'       
"""

OPEN_QUOTE_TOKENS = {'\u00bb','\u00ab','\u003d', '\u00af','\u201d','\u0027', '\u2018'
                     '\u201c','\u007e', '\u201e', '\u00ab','\u0022', '\u2019'}
CLOSE_QUOTE_TOKENS = {'\u00bb', '\u003d', '\u00af','\u201d','\u0027', '\u201c',
                      '\u007e', '\u0022', '\u2019'}
QM_COUNT = {'\u00bb': 0,'\u003d': 0, '\u00af': 0, '\u201d': 0,
            '\u201c': 0, '\u007e': 0, '\u0027': 0, '\u0022': 0,
            '\u2019': 0} 

SPLIT_TRIGGERS = TERMINAL_PUNCT.union(CLOSE_BRACKETS).union(CLOSE_QUOTE_TOKENS)
SEEN_SENT = []

# ── CoNLL-U I/O ───────────────────────────────────────────────────────────────

def parse_conllu(path):
    sentences, current = [], None
    with open(path, encoding='utf-8') as fh:
        for raw in fh:
            line = raw.rstrip('\n')
            if line.startswith('# sent_id'):
                sid = line.split('=', 1)[1].strip()
                current = {'sent_id': sid, 'comments': [line], 'tokens': []}
            elif line.startswith('#'):
                if current is not None:
                    current['comments'].append(line)
            elif line.strip() == '':
                if current is not None:
                    sentences.append(current)
                    current = None
            else:
                if current is not None:
                    current['tokens'].append(line.split('\t'))
    if current is not None:
        sentences.append(current)
    return sentences


def write_conllu(sentences, path):
    with open(path, 'w', encoding='utf-8') as fh:
        for sent in sentences:
            for c in sent['comments']:
                fh.write(c + '\n')
            for tok in sent['tokens']:
                fh.write('\t'.join(tok) + '\n')
            fh.write('\n')


# ── token helpers ─────────────────────────────────────────────────────────────
def is_regular(tok):
    return bool(re.fullmatch(r'\d+', tok[0]))


def is_mwt(tok):
    return bool(re.fullmatch(r'\d+-\d+', tok[0]))


def regular(tokens):
    return [t for t in tokens if is_regular(t)]


def reconstruct_text(tokens):
    NO_SPACE_BEFORE = set('.,;:!?"\')]}\u2026\u2013\u2014\u00bb')
    NO_SPACE_AFTER  = set('"\'([{\u2026\u00ab')
    out = []
    for tok in tokens:
        form = tok[1]
        if out and form not in NO_SPACE_BEFORE and out[-1] not in NO_SPACE_AFTER:
            out.append(' ')
        out.append(form)
    return ''.join(out)


def build_id_map(tokens, offset=0):
    """Map old str token-IDs → new str token-IDs starting at offset+1."""
    id_map  = {}
    counter = offset
    for tok in tokens:
        raw = tok[0]
        if is_regular(tok):
            counter += 1
            id_map[raw] = str(counter)
        elif is_mwt(tok):
            a, b = raw.split('-')
            span = int(b) - int(a)
            counter += 1
            id_map[a] = str(counter)
            id_map[b] = str(counter + span)
    return id_map


def renumber(tokens, offset=0, valid_old_ids=None, flag_cross=False):
    """
    Renumber token IDs (and HEAD values) starting at offset+1.
    Returns (new_tokens, warnings).

    valid_old_ids   – set of old IDs that are in-scope; HEAD references
                      pointing outside are set to 0 and flagged.
    flag_cross      – emit a warning for each out-of-scope HEAD ref.
    """
    if valid_old_ids is None:
        valid_old_ids = {t[0] for t in tokens if is_regular(t)}

    id_map   = build_id_map(tokens, offset)
    warnings = []
    result   = []
    counter  = offset

    for tok in tokens:
        new = tok.copy()
        raw = tok[0]

        if is_regular(tok):
            counter  += 1
            new[0]    = str(counter)
            head      = tok[6]

            if re.fullmatch(r'\d+', head):
                if head == '0':
                    new[6] = '0'
                elif head in valid_old_ids and head in id_map:
                    new[6] = id_map[head]
                else:
                    # cross-boundary
                    if flag_cross:
                        warnings.append(
                            f'token {tok[0]} ("{tok[1]}"): '
                            f'HEAD {head} outside segment → reset to 0'
                        )
                    new[6] = '0'
                    misc   = tok[9] if tok[9] != '_' else ''
                    tag    = f'CrossRef=orig_head:{head}'
                    new[9] = (misc + '|' + tag).lstrip('|')

        elif is_mwt(tok):
            a, b  = raw.split('-')
            span  = int(b) - int(a)
            counter += 1
            new[0]  = f'{counter}-{counter + span}'

        result.append(new)

    return result, warnings

# ── help functions ─────────────────────────────────────────────────────────────

def count_if_not_clitic(sent, qm):
    count = 0

    for i, t in enumerate(sent):
        if t != qm:
            continue

        previous_form = sent[i - 1] if i > 0 else None
        form = sent[i + 1] if i + 1 < len(sent) else None
        next_form = sent[i + 2] if i + 2 < len(sent) else None

        if (
            previous_form is not None
            and form in CLITICS
            and previous_form.startswith(('s', 'x', 'l'))
        ):
            continue

        if (
            form in CLITICS
            and next_form is not None
            and next_form.startswith(('s', 'nt', 'm', 'll', 't', 've', 'd', 're'))
        ):
            continue

        count += 1

    return count


def is_curly_qm_continuation(reg1, reg2): 
    """
    Keeps record of quotation marks(qm) to define if qm is a continuation of the previous sentence.
    """
    global SEEN_SENT
    
    sent1 = [t[1] for t in reg1]
    sent2 = [t[1] for t in reg2]
    if sent1[:len(SEEN_SENT)] == SEEN_SENT:
        sent_to_count = sent1[len(SEEN_SENT):]
    else:
        sent_to_count = sent1

    qm_list1 = [qm for qm in QM_COUNT.keys() if qm in sent1] 
    qm_list2 = [qm for qm in QM_COUNT.keys() if qm in sent2]
    qm_list = list(set(qm_list1 + qm_list2))
   
    for qm in qm_list:
        if len(sent2) == 1 and sent2[0] == qm:
            QM_COUNT[qm] += count_if_not_clitic(sent1, qm)
            if QM_COUNT[qm] % 2 == 1:
                QM_COUNT[qm] -= count_if_not_clitic(sent1,qm)
                return True
            QM_COUNT[qm] -= count_if_not_clitic(sent1, qm)
            return False
        if len(sent1) == 1 and sent1[0] == qm:
            if sent2[0][0].isalpha() or sent2[0][0].isdigit():
                QM_COUNT[qm] = 0
                return True
            return False
        else:
            if count_if_not_clitic(sent_to_count, qm) % 2 == 1:
                QM_COUNT[qm] += count_if_not_clitic(sent_to_count, qm)
            SEEN_SENT = sent1
            return False   


def is_bare_punctuation_sentence(sent):
    """
    Return True if the sentence consists of nothing but a single bracket,
    quotation mark, or punctuation token (e.g. a sentence that is only '(' or
    only ''').  Such sentences should always be merged with their neighbour.
    """
    
    reg = regular(sent['tokens'])
    if len(reg) == 1:
        form = reg[0][1]
        if form in OPEN_BRACKETS or form in CLOSE_BRACKETS \
                or form in OPEN_QUOTE_TOKENS or form in CLOSE_QUOTE_TOKENS:
            return True
    return False

# ── detection ─────────────────────────────────────────────────────────────────

def find_split_points(tokens):
    reg  = [(i, t) for i, t in enumerate(tokens) if is_regular(t)]
    cuts = []
    
    for j, (i, tok) in enumerate(reg):
        if j == len(reg) - 1:
            break
        form      = tok[1]
        next_form = reg[j + 1][1][1]

        if form in TERMINAL_PUNCT: # used to be "if form in SPLIT_TRIGGERS:"
            if next_form in CLOSE_QUOTE_TOKENS:
                lookahead_j = j + 1
                quote_cut = []
                while lookahead_j < len(reg) and reg[lookahead_j][1][1] in CLOSE_QUOTE_TOKENS:
                    quote_cut.append(reg[lookahead_j][0])
                    lookahead_j += 1
                if lookahead_j >= len(reg):
                    continue
                lookahead_form = reg[lookahead_j][1][1]
                first = lookahead_form[0] if lookahead_form else ''
                if first.isupper() or first.isdigit() or first in OPEN_QUOTE_TOKENS:
                    cuts.append(i) # after the trigger
                    cuts.extend(quote_cut) # after the closing or opening quotes               
            else:
                first = next_form[0] if next_form else ''
                if first.isupper() or first.isdigit() or first in OPEN_QUOTE_TOKENS:
                    cuts.append(i)
        elif form in OPEN_BRACKETS and j == 0:
            cuts.append(i)
    return cuts

def needs_merge(sent, next_sent): 
    """ Return True when `sent` should be joined with `next_sent`.

    Decision order
    --------------
    1. `sent` is a bare bracket/quote token             -> merge forward
    2. `next_sent` is a bare closing-quote token        -> pull it in
    3.  `sent` does not end with genuine terminal punctuation    -> merge forward
    4.  Everything else  -> do not merge
    """

    reg1 = regular(sent['tokens'])
    reg2 = regular(next_sent['tokens'])
    
    if not reg1 or not reg2:
        return False
    last_form = reg1[-1][1]
    
    #1
    if is_bare_punctuation_sentence(sent):
        return True
    #2
    if is_curly_qm_continuation(reg1, reg2):
        return True
    #3
    elif last_form not in SPLIT_TRIGGERS:
        return True
    #4
    return False


# ── transformations ───────────────────────────────────────────────────────────

def do_split(sent):
    """Split `sent` at every detected split point.  Returns (parts, warnings)."""
    
    cuts   = find_split_points(sent['tokens'])
    if not cuts:
        return [sent], []

    orig_id  = sent['sent_id']
    tokens   = sent['tokens']
    all_warn = []

    boundaries = sorted(set(cuts))
    chunks, start = [], 0
    for cut in boundaries:
        chunks.append(tokens[start:cut + 1])
        start = cut + 1
    chunks.append(tokens[start:])
    chunks = [c for c in chunks if c]

    parts = []
    for k, chunk in enumerate(chunks, 1):
        valid    = {t[0] for t in chunk if is_regular(t)}
        new_toks, warns = renumber(chunk, offset=0,
                                   valid_old_ids=valid, flag_cross=True)
        all_warn.extend(warns)
        new_text = reconstruct_text(new_toks)
        new_id   = f'{orig_id}_{k}'

        comments = []
        for c in sent['comments']:
            if c.startswith('# sent_id'):
                comments.append(f'# sent_id = {new_id}')
            elif c.startswith('# text'):
                comments.append(f'# text = {new_text}')
            else:
                comments.append(c)

        parts.append({'sent_id': new_id, 'comments': comments, 'tokens': new_toks})
    #print("PARTS", parts)
    return parts, all_warn




def do_merge(sent1, sent2):
    """Merge sentences.  Returns (merged_sent, warnings)."""
    
    new_id  = f'{sent1["sent_id"]}_{sent2["sent_id"]}'
    offset  = len(regular(sent1['tokens']))
    part1, w1 = renumber(sent1['tokens'], offset=0,      flag_cross=False)
    part2, w2 = renumber(sent2['tokens'], offset=offset, flag_cross=False)

    warns  = w1 + w2
    roots2 = [t for t in part2 if is_regular(t) and t[6] == '0']
    if roots2:
        warns.append(
            f'{len(roots2)} root(s) from "{sent2["sent_id"]}" kept (HEAD=0): '
            + ', '.join(f'{t[0]}("{t[1]}")' for t in roots2)
            + ' — review HEAD/DEPREL'
        )

    merged_toks = part1 + part2
    merged_text = reconstruct_text(merged_toks)

    comments = []
    for c in sent1['comments']:
        if c.startswith('# sent_id'):
            comments.append(f'# sent_id = {new_id}')
        elif c.startswith('# text'):
            comments.append(f'# text = {merged_text}')
        else:
            comments.append(c)

    return ({'sent_id': new_id, 'comments': comments, 'tokens': merged_toks},
            warns)


# ── main pipeline ─────────────────────────────────────────────────────────────

def fix_segmentation(sentences):
    """Apply split then merge passes.  Returns (fixed, report)."""
    
    report = {'splits': [], 'merges': []}

    # Pass 1 – splits ──────────────────────────────────────────────────────────

    after_splits = []
    for sent in sentences:
        cuts = find_split_points(sent['tokens'])
        if cuts:
            parts, warns = do_split(sent)
            report['splits'].append({
                'original_id': sent['sent_id'],
                'new_ids':     [p['sent_id'] for p in parts],
                'cut_forms':   [sent['tokens'][c][1] for c in cuts],
                'warnings':    warns,
            })
            after_splits.extend(parts)
        else:
            after_splits.append(sent)
    
    
    # ── DEBAGGING  ─────────────────────────────────────────────────────────
    # return after_splits, report
    # ── DEBAGGING  ─────────────────────────────────────────────────────────
    
    # Pass 2 – merges ───────────────────────────────────────────────────────────
      
    after_merges = []
    i = 0
    while i < len(after_splits):
        sent = after_splits[i]
        merge_log = []          # accumulate per-step info for the report

        while i + 1 < len(after_splits) and needs_merge(sent, after_splits[i + 1]):
            nxt           = after_splits[i + 1]
            merged, warns = do_merge(sent, nxt)
            merge_log.append({
                'id1':      sent['sent_id'],
                'id2':      nxt['sent_id'],
                'new_id':   merged['sent_id'],
                'warnings': warns,
            })
            sent = merged
            i += 1

        if merge_log:
            report['merges'].append({
                'id1':      merge_log[0]['id1'],
                'id2':      merge_log[-1]['id2'],
                'new_id':   sent['sent_id'],
                'warnings': [w for m in merge_log for w in m['warnings']],
            })

        after_merges.append(sent)
        i += 1

    return after_merges, report


def print_report(report, n_before, n_after, lf):
    splits = report['splits']
    merges = report['merges']
    line   = '═' * 62

    lf.write(f'\n{line}\n')
    lf.write('  SEGMENTATION FIX REPORT\n')
    lf.write(line + '\n')
    lf.write(f'  Sentences before : {n_before} \n')
    lf.write(f'  Sentences after  : {n_after} \n')
    lf.write(f'  Splits applied   : {len(splits)} \n')
    lf.write(f'  Merges applied   : {len(merges)} \n')

    if splits:
        lf.write('\n── Splits ' + '─' * 52 + '\n')
        for s in splits:
            new = '  +  '.join(f'"{x}"' for x in s['new_ids'])
            lf.write(f'  "{s["original_id"]}"  →  {new} \n')
            lf.write(f'    split trigger(s): {s["cut_forms"]} \n')
            for w in s['warnings']:
                lf.write(f'    ⚠  {w}\n')

    if merges:
        lf.write('\n── Merges ' + '─' * 52 + '\n')
        for m in merges:
            lf.write(f'  "{m["id1"]}" + "{m["id2"]}"  →  "{m["new_id"]}" \n')
            for w in m['warnings']:
                lf.write(f'    ⚠  {w} \n')

    if not splits and not merges:
        lf.write('\n  No segmentation issues detected. \n')

    lf.write(line + '\n')


# ── entry point ───────────────────────────────────────────────────────────────
def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    input_path  = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else \
                  re.sub(r'(\.txt)?$', '_fixed.txt', input_path, count=1)
    
    with open ("log.txt", 'w') as lf:
      lf.write(f'Run started: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n\n')
      n = 0
      for file in sorted(os.listdir(input_path)):
        if file.endswith(".txt"):
            input_file = os.path.join(input_path, file)
            output_file = os.path.join(output_path, file)
            lf.write(f'Reading  "{input_file}" …{n}\n')
            sentences = parse_conllu(input_file)
            lf.write(f'  {len(sentences)} sentences loaded. \n')

            fixed, report = fix_segmentation(sentences)

            print_report(report, len(sentences), len(fixed), lf)

            write_conllu(fixed, output_file)
            lf.write(f'Written  "{output_file}"  ({len(fixed)} sentences). \n')
            n += 1

if __name__ == '__main__':
    main()