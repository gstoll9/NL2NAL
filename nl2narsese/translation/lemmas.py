import re
import sys
import time
import subprocess
import nltk as nltk
from nltk import sent_tokenize, word_tokenize
from nltk.corpus import stopwords
from nltk.stem import WordNetLemmatizer
from nltk.corpus import wordnet

lemmatizer = WordNetLemmatizer()

text = open('./translation/parsed/parsed.txt', 'r')
text = text.readlines()
text = text[0].split()
wcg = [word.split('/') for word in text]

lemmas = []
for pair in wcg:
    pos = pair[1]
    word = pair[0]
    print(word)
    if pos in ['JJ']:
        lemma = lemmatizer.lemmatize(word, 'a')
        lemmas.append([word, lemma])
    elif pos in ['NN', 'NNS']:
        lemma = lemmatizer.lemmatize(word, 'n')
        lemmas.append([word, lemma])
    elif pos in ['VB', 'VBD', 'VBG', 'VBN', 'VBP', 'VBZ']:
        lemma = lemmatizer.lemmatize(word, 'v')
        lemmas.append([word, lemma])
    elif pos in ['RB']:
        lemma = lemmatizer.lemmatize(word, 'r')
        lemmas.append([word, lemma])
    elif pos not in ['.']:
        lemmas.append([word, word])

predicate = ""
for pair in lemmas:
    pred = "lemma('" + pair[0] + "', '" + pair[1] + "').\n"
    predicate = predicate + pred

f = open('./translation/lemmas/parsed.txt', 'w')
f.write(predicate)
f.close()
