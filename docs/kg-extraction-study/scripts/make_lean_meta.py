"""Write a lean copy of a vault's meta.yaml: no entity description/context, no
relationship description/properties/context/bidirectional. Asserts every edit."""
import sys
import yaml

src, dst = sys.argv[1], sys.argv[2]
s = open(src, encoding='utf-8').read()


def cut(old, new='', n=1):
    global s
    assert s.count(old) == n, (old[:60], s.count(old))
    s = s.replace(old, new)


# ── entities ──
cut('''    3. DESCRIPTION QUALITY
       Write descriptions as {{PERSONA}} would -- specific to this document's content, never a generic textbook definition.

    4. CONTEXT SNIPPETS
       Extract 2-4 verbatim quotes from the text that best characterise this entity.
       Preserve exact wording. These are used for RAG enrichment.

    5. DO NOT HALLUCINATE''', '''    3. DO NOT HALLUCINATE''')
cut('''    6. SINGULAR FORM''', '''    4. SINGULAR FORM''')
cut('''      "type":              string,   // the subtype from the list above
      "description":       string,   // 2-4 sentence summary specific to this document
      "context":           array,    // verbatim text snippets where entity appears
    }''', '''      "type":              string,   // the subtype from the list above
    }''')
cut('''      □ Context snippets are verbatim from text?
''')

# ── relationships ──
cut('''    (EntityA)-[RELATES_TO {
      rel_type:      string  (semantic classifier -- ONE of the values listed for this pair below; NEVER an entity class name)
      description:   string  (human-readable summary of this specific relationship)
      properties:    object  (flexible, rel_type-specific details)
    }]->(EntityB)''', '''    (EntityA)-[RELATES_TO {
      rel_type:      string  (semantic classifier -- ONE of the values listed for this pair below; NEVER an entity class name)
    }]->(EntityB)''')
cut('''
    4. PROPERTIES MAP
       The properties object is flexible and rel_type-specific -- capture whatever
       detail the text gives for that specific relationship instance.''')
cut('''      "rel_type":      string,  // semantic classifier -- from the list above, never a class name
      "description":   string,  // human-readable summary
      "properties":    object,  // rel_type-specific properties
      "context":       string,  // verbatim text context from which relationship is derived
      "bidirectional": boolean  // is this relationship two-way?
    }''', '''      "rel_type":      string   // semantic classifier -- from the list above, never a class name
    }''')
cut('''      □ Descriptions are specific to this relationship instance?
''')
cut('''      □ Bidirectional flag is correct?
''')

data = yaml.safe_load(s)
assert isinstance(data.get('prompt_templates'), dict)
open(dst, 'w', encoding='utf-8').write(s)
print('ok', dst)
