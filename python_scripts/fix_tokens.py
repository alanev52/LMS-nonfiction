"""
CoNLL-U Tokenization Fixer: Punctuation Splitting
==================================================

1. Splits tokens containing a white space or punctuation with the exceptions for sec.421
e.g. 'Constant”och' → 'Constant' + '”' + 'och', but not 'till”ståndet' (NB! the cases are hardcoded)
2. Merges shortenings and known abbreviations as well as multicharacter punctuations: "---" or "..."
3. Removes footnote number e.g. '”Gustavus”336'  → '”Gustavus”'  (the number is deleted)
4.Fixes malformed tokenization in CoNLL-U files where:
  
  (i) multiword abbreviations have been over-split into fragments
       e.g. d. / v. / s. → d.v.s.
  (ii)  a leading/trailing  and both-sides punctuation mark has been merged with the following word
       e.g. '"stod' → '"' + 'stod'  
       e.g. 'stod"' → 'stod' + '"'
       e.g. 'bar.' → 'bar' + '.'  (but not 'kl.' → 'kl' + '.')
       e.g. '"bar"' → '"' + 'bar' + '"'
  (iii)  a token contains an internal dash that should be split
         e.g. 'bar--bar' → 'bar' + '--' + 'bar'
  (iv)  a token contains footnotes/artifacts (e.g. bar80) that should be cleaned by removing digits



Input:  Directory of CoNLL-U files (.conllu) from SDK tokenized/segmented by Udpipe, containing the above tokenization errors.
Output: Corrected CoNLL-U files written to the specified output directory
        and "artifacts_in_tokens.txt" log of tokens that contained footnotes/artifacts, that were cleaned by removing digits.

Usage:
    python fix_tokens.py input_path [output_path]

Note: 
    The script does not resolve sentence segmentation errors, use firther fix_segmentation.py 
"""

import re
import sys
import os
import unicodedata
from collections import defaultdict


# Tokens that look like word+period but should NOT be split
ABBREV_WORDS = {'&c', 'aftr', 'apg', 'apr', 'aug', 'bl', 'blaang', 
                'br', 'd:lr', 'd:o', 'd:r', 'dec', 'dr', 'drottn', 
                'dvs', 'dä', 'ed', 'eg', 'em', 'enl', 'etc', 'ev', 
                'ex', 'febr', 'fr', 'förf', 'förf:n', 'gr', 'gust', 
                'hist', 'hj', 'hr', 'häft', 'inb', 'jes', 'jon', 
                'jul', 'jun', 'kap', 'kl', 'kongl', 'kor', 
                'kr', 'kub', 'lisp', 'luk', 'm:ll', 'm:me', 'm:r',
                'm:s', 'm:ts', 'maj', 'maj:t', 'maj:ts', 'mark', 
                'matt', 'mfl', 'mm', 'mom', 'moseb', 'mr', 'n:o',
                'n:r ', 'nfr', 'nov', 'nr', 'nv', 'obs', 'okt', 
                'ostl', 'osv', 'perf', 'petr', 'praktuppl', 'ps', 
                'rec', 'rom', 's:mt', 's:r', 's:s', 's:t', 's:ta', 'sep', 
                'sept', 'sid', 'sk', 'skålp', 'sn', 'sos', 'sp', 'st', 
                'stf', 'sv', 'tex', 'tim', 'ufr', 'uppb', 'utg', 'vet',
                'wh', 'wilh', 'öfvers', 'gal'}


ABBREV_RE = re.compile(
    r'^(?:' +
    '|'.join(re.escape(w) for w in ABBREV_WORDS) +
    r')\.?$',
    re.IGNORECASE
)
# Single-letter tokens that are words, not abbreviation fragments
SINGLE_LETTER_WORDS = {'i', 'å', '£'}

# Regex patterns — compiled once at module level
BOTH  = re.compile(r'^([#=‘¯"\'\”\(\[{«»„""”()＝^+])([\w].*?)([=‘¯"\'\)\]{#»“""”\.,;):!＝^+])$')  # "bar" → " + bar + "
LEAD  = re.compile(r'^([-\│=¯"\'\”\(\[{«»’„―‘"⎪"”“#′~–⎰⎬\/⎱└┴┌┤┼┐┬├─✝†£№§⎫]{1,2})(.*|)$')   # "bar → " + bar
TRAIL = TRAIL = re.compile(r'^(.*\w?[\.|\?|!]?)([¯‘"\'\”)\]{}’»)""”“\.“,;:!?=#│″℔°%´⎭⎫])$')  # bar|" → bar + |" 
PUNCT = re.compile(r'^([\*|\w]+)([,;:!?.()])$')   # word+punct: bar. → bar + .  (but not kl. → kl + .)
DASH = re.compile(r'^([a-zA-ZåäöÅÄÖ|»\w\.]+.*)(—|--+)([»|a-zA-ZåäöÅÄÖ\1-9\w]+[.?!]*)$') # bar--bar → bar + -- + bar
PUNCT_INSIDE = re.compile(r'[^\w|\d|”|æ]')
MULTI_PUNCT = re.compile(r'[—\.\*\-]+')
TRUE_QM_INSIDE = ['redivivus”hafvavidromo','constant”och','skrifvit”eine'] 
# TRUE_QM_INSIDE should be splitted, other cases are original writing:
# ut”länningen, sannin”gen, exem”pel, för”hålla, gud”fruktiga, fler”faldigt,
# till”ståndet, karakterutveck”lande


ABBREVIATIONS =  []

def build_fields(fields, node):
    """Return a new CoNLL-U field list with token replaced by node."""
    node_fields = ['_'] * len(fields)
    node_fields[0] = fields[0]   # index placeholder; renumber() overwrites this
    node_fields[1] = node
    return node_fields


def contains_footnotes(token):
    """Check if a token contains digits (footnotes/artifacts)
      and return the indices and the number."""
    token_with_artifact = defaultdict(list)
    characters = list(token)
    num = ''
    ind = set()
    
    if "/" in characters:
        return False
    if ":" in characters[:-1]:
        return False
    if '-' in characters:
        return False
    
    for i, c in enumerate(characters):
        if any(not l.isdigit() for l in token) and c.isnumeric():
            num += c
            ind.add(i)
    if num:
        token_with_artifact[token].append([ind, num])
        return token_with_artifact
    return False


def renumber(results):
    """Renumber token indices sequentially, resetting at each blank line."""
    out = []
    counter = 1
    for line in results:
        if line.startswith('#') or line.strip() == '':
            out.append(line)
            if line.strip() == '':
                counter = 1
        else:
            fields = line.split('\t')
            fields[0] = str(counter)
            counter += 1
            out.append('\t'.join(fields))
    return '\n'.join(out)


def is_abbrev_fragment(token):
    """
    Match a single letter with optional period: d. v. s t etc.
    Excludes known single-letter words (i, å ).
    """
    bare = token.rstrip('.')
    t = ''.join(tc.lower() for tc in list(token) if tc != ".")
    real_t = ''.join(tc for tc in list(token) if tc != ".")
    
    if bare in SINGLE_LETTER_WORDS or bare == ":":
        return False
    return any(t in w for w in ABBREV_WORDS) or re.fullmatch(r'[a-zåäö|£|§]', real_t)


def is_abbrev_continuation(fragments, token):
    """Match known multi-character abbreviation fragments: ex. fl. etc."""
    token_char = list(token)
    token_to_check = ''.join(c for c in token_char if c != '.')
    fragments_to_check = ''.join(c.lower().rstrip(".") for c in fragments if c != '.')

    if fragments[-1] == '.' and token == '.' or fragments == ['.']:
        return False
    return any(fragments_to_check+token_to_check in w for w in ABBREV_WORDS) 
  

def is_join_abbrev(token):
    """Check if a token is a known abbreviation that should not be split."""
    token_char = list(token)

    if isinstance(token, list) and ABBREV_RE.match(token[0].replace('.', '')):
        return True
        
    token_to_check = ''.join(c.lower().rstrip('.') for c in token_char if c != '.')
    return token_to_check in ABBREV_WORDS


def is_punct_split(token):
    """Return PUNCT match only if the token is not a known abbreviation."""
    m = PUNCT.match(token)

    if not m:
        return None
    if m.group(1).isupper() and m.group(1).isalpha():
        return None 
    
    m_token = m.group(1).lower().split()
    m_to_check = ''.join(c.lower() for c in m_token if c != '.')

    if m_to_check in ABBREV_WORDS:
        return None
    return m


def remove_digits(token):
    """Remove digits from a token, but only if it contains 
    more than one non-digit character and ends with a digit."""
    if not token:
        return token
    non_digit_char = 0
    for char in token:
        if not char.isdigit():
            non_digit_char +=1

    cleaned_tok = ''
    if non_digit_char > 1 and token[-1].isdigit():
        cleaned_tok = token.rstrip('0123456789')
        return cleaned_tok
    return token    


def merge_abbrev_fragments(lines):
    """Merge over-split abbreviation fragments into single tokens.

    Handles:
      d. v. s.      → d.v.s.
      o. s. v.      → o.s.v.
      t. ex.        → t.ex.
      o. s. v [.]   → o.s.v.  (orphan trailing period absorbed)
    """
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]

        if line.startswith('#') or line.strip() == '':
            result.append(line)
            i += 1
            continue

        fields = line.split('\t')
        
        if not is_abbrev_fragment(remove_digits(fields[1])):
            result.append(line)
            i += 1
            continue
          
        fragments = [fields[1]]
     
        j = i + 1
        while j < len(lines):
            next_fields = lines[j].split('\t')
            if len(next_fields) < 2:  # finds sentence stop
                break
            next_token = remove_digits(next_fields[1]) if contains_footnotes(next_fields[1]) else next_fields[1]
            if is_abbrev_continuation(fragments, next_token):
                fragments.append(next_token)
                j += 1                              
            elif next_token == '.' and not fragments[-1].endswith('.'): 
                fragments.append(next_token) # absorb orphan trailing period
                j += 1
                break
            else:
                break

        # Single bare letter with no following fragments — not an abbreviation
        if len(fragments) == 1:
            result.append(line)
            i += 1
            continue
        
        merged_fields = ['_'] * len(fields)
        merged_fields[0] = fields[0]
        merged_fields[1] = ''.join(fragments)
        ABBREVIATIONS.append(''.join(fragments))
        result.append('\t'.join(merged_fields))
        i = j
    return result


def is_known_abbrev(token):
    """Check if a token is a known abbreviation that should not be split."""
    bare = token.rstrip('.')
    if bare not in SINGLE_LETTER_WORDS:
        return bare.lower() in ABBREV_WORDS or len(bare) <= 1 
    

def is_broken_initials(token):
    """Match a sequence of single-letter initials, e.g. A. B"""
    return re.fullmatch(r'([A-ZÅÄÖ]\.)([A-ZÅÄÖ]+)', token) is not None


def is_ord_num(token):
    """Match a token that looks like an ordinal number, e.g. 1:a, 2:nd"""
    return re.match(r'\d+:[a-zåäö]', token) is not None


def is_multi_num(token):
    """Match a token that looks like a multi-digit 
    number with a comma, period, or dash, e.g. 1,000 or 2.5 or 3–4"""
    return re.fullmatch(r'.*\d+[,\.–]\d.*', token) is not None


def join_multi_punct(lines):
    """Join a sequence of single-letter initials, e.g. A. B . → A.B."""
    result = []
    i = 0
    
    while i < len(lines):
        line = lines[i]
        if line.startswith('#') or line.strip() == '':
            result.append(line)
            i += 1
            continue

        fields = line.split('\t')
        
        if not MULTI_PUNCT.search(fields[1]):
            result.append(line)
            i += 1
            continue
        
        fragments = [fields[1]]

        j = i + 1
        while j < len(lines):
            next_fields = lines[j].split('\t')
            if len(next_fields) < 2:
                break
            next_token = remove_digits(next_fields[1]) if contains_footnotes(next_fields[1]) else next_fields[1]
            if not any(c for c in fragments[0] if c.isalpha()) and '.' in fragments[0] and '.' == next_token:
                fragments.append(next_token)
                j +=1  

            elif '—' in fragments[0] and '—' in next_token:
                fragments.append(next_token)
                j +=1   

            elif '-' in fragments[0] and '-' in next_token:
                fragments.append(next_token)
                j +=1 

            elif '*' in fragments[0] and '*' in next_token:
                fragments.append(next_token)
                j +=1 
            else:
                break

        # Single bare letter with no following fragments — not an abbreviation
        if len(fragments) == 1:
            result.append(line)
            i += 1
            continue
        
        merged_fields = ['_'] * len(fields)
        merged_fields[0] = fields[0]
        merged_fields[1] = ''.join(fragments)
        result.append('\t'.join(merged_fields))
        i = j
   
    return result


def token_to_split(token):
    """Determine if a token should be split 
    based on punctuation and known abbreviations."""
    if token.lower() in TRUE_QM_INSIDE:
        
        return True
    elif is_multi_num(token):
        return False
    elif is_ord_num(token):
        return False
    elif PUNCT_INSIDE.search(remove_digits(token)):
        return True
    else:
        return False


def split_at_punct(s, i):
    return s[:i], s[i], s[i+1:]


def split_on_all_puncts(s):
    parts = [s]
    result = []
    iterations = 0
    
    while parts:
        iterations += 1
        if iterations > 150:  # safety check
            print(f"INFINITE LOOP in split_on_all_puncts: parts={parts}")
            break
        current = parts.pop(0)
        if not current:  # skip empty strings
            continue

        if len(current) == 1 or not token_to_split(current):
            result.append(current)
            continue

        punct_ind = next((i for i, c in enumerate(current) 
                         if unicodedata.category(c).startswith('S')
                         or unicodedata.category(c).startswith('P')), None)
        
        if punct_ind is None:
            result.append(current)  # no punct, keep as is
        else:
            before, punct, after = split_at_punct(current, punct_ind)
            parts = [p for p in [before, punct, after] if p] + parts # put them back in queue to check for more puncts
    
    return result


def split_multi_token(lines):
    results = []
    line_i = 0
    while line_i < len(lines):
        line = lines[line_i]
        fields = line.split('\t')
        if line.startswith('#') or line.strip() == '':
            results.append(line)
            line_i += 1
            continue
        elif '\xad' in fields[1]:
            nodes = fields[1].split('\xad')
        elif len(remove_digits(fields[1].lower()).split(' ')) > 1:
            nodes = remove_digits(fields[1]).split(' ')

            for node in nodes:
                results.append("\t".join(build_fields(fields, node)))
        elif not token_to_split(remove_digits(fields[1].lower())):
            results.append(line)
        else:
            nodes = split_on_all_puncts(fields[1])
            for node in nodes:
                results.append("\t".join(build_fields(fields, node)))
        line_i +=1 
    return results


def fix_tokens(text):
    lines = split_multi_token(text.splitlines())
    lines = merge_abbrev_fragments(lines)
    lines = join_multi_punct(lines) 
    results = []
    sec = 'unknown'      
    sent_id = 'unknown'
    count_cleared_art = 0
    
    
    with open("artifacts_in_tokens.txt", 'a') as af:  
        for line in lines:
            if line.startswith('#') or line.strip() == '':
                results.append(line)
                if line.startswith('# ID:'):  # ← only update when it's actually an ID line
                    sec = line.split(' ')[-1].strip()
                elif line.startswith('# sent_id ='):
                    sent_id = line.split(' ')[-1].strip()
                continue

            fields = line.split('\t')
            if len(fields) < 2:
                results.append(line)
                continue

            original = fields[1]
            nodes = None   # reset every iteration
            token = original
            
            if is_join_abbrev(token):
                ABBREVIATIONS.append(token)
            
            
            token_with_artifacts = contains_footnotes(original)
            if token_with_artifacts:  
                count_cleared_art += 1
                token = remove_digits(original)
                fields[1] = token         
                           
                if count_cleared_art == 1:
                    af.write(f'- {sec} --------------------------------------------------\n')
                af.write(f'{sec}: in {sent_id} {original} → {token}\n')


            if is_known_abbrev(token):  # ← kl. skålp. kr. etc — never split
                results.append('\t'.join(fields))
                continue

            if MULTI_PUNCT.fullmatch(token):
                results.append('\t'.join(fields))
                continue

            p = is_punct_split(token)
            m = BOTH.match(token)
            d = DASH.match(token)

            if p:
                nodes = [p.group(1), p.group(2)]
            elif d:
                nodes = [d.group(1), d.group(2), d.group(3)]
            elif m:
                nodes = [m.group(1), m.group(2), m.group(3)]
            else:
                l = LEAD.match(token) 
                if l:
                    nodes = [l.group(1), l.group(2)]
                else:
                    t = TRAIL.match(token)    
                    if t:
                        if t.group(1).lower() + t.group(2) in ABBREVIATIONS: # or token in ABBREVIATIONS:
                            nodes = None
                        else:
                            nodes = [t.group(1), t.group(2)]
                            
            if nodes:
                for node in nodes:
                    results.append('\t'.join(build_fields(fields, node)))
            
                
            else:
                results.append('\t'.join(fields)) 
        af.write(f'- {count_cleared_art} --------------------------------------------\n')
        return renumber(results)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    input_dir  = sys.argv[1]
    output_dir = sys.argv[2] if len(sys.argv) > 2 else \
                  re.sub(r'(\.txt)?$', '_fixed.txt', input_dir, count=1)

    os.makedirs(output_dir, exist_ok=True)

    for input_file in sorted(os.listdir(input_dir)): #[60:69]
        conllu_to_fix = os.path.join(input_dir, input_file)
        if os.path.isdir(conllu_to_fix):
            continue
    
        out_file=os.path.join(output_dir, input_file)
      
        with open(conllu_to_fix, encoding='utf-8') as f:
            text = f.read()
        new_text = fix_tokens(text)

        with open(out_file, 'w', encoding='utf-8') as of:
            of.write(new_text)
        print(f"Wrote {out_file}_________________________________________________")


