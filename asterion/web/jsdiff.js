// jsdiff 10.0.1 | BSD-3-Clause | Copyright (c) 2009-2015, Kevin Decker
// Generated ESM subset. See ../licenses/jsdiff.txt and docs/development.md.
// node_modules/diff/libesm/util/yield.js
var enqueueTaskCalls = 0
var lastSetTimeoutTime = 0
function enqueueTask(callback) {
  if (++enqueueTaskCalls % 10 == 0 && Date.now() - lastSetTimeoutTime >= 50) {
    lastSetTimeoutTime = Date.now()
    setTimeout(callback, 0)
    return
  }
  const { port1, port2 } = new MessageChannel()
  port1.onmessage = () => {
    port1.close()
    callback()
  }
  port2.postMessage(void 0)
}

// node_modules/diff/libesm/diff/base.js
var Diff = class _Diff {
  diff(oldStr, newStr, options = {}) {
    let callback
    if (typeof options === "function") {
      callback = options
      options = {}
    } else if ("callback" in options) {
      callback = options.callback
    }
    const oldString = this.castInput(oldStr, options)
    const newString = this.castInput(newStr, options)
    const oldTokens = this.removeEmpty(this.tokenize(oldString, options))
    const newTokens = this.removeEmpty(this.tokenize(newString, options))
    return this.diffWithOptionsObj(oldTokens, newTokens, options, callback)
  }
  diffWithOptionsObj(oldTokens, newTokens, options, callback) {
    var _a
    const done = (lastComponent) => {
      let components = []
      for (let component = lastComponent; component; ) {
        const previous = component.previousComponent
        delete component.previousComponent
        components.push(component)
        component = previous
      }
      components.reverse()
      if (plan) {
        components = this.expandDiscarded(components, plan, options)
      }
      let value = this.buildValues(components, newTokens, oldTokens)
      value = this.postProcess(value, options)
      if (callback) {
        enqueueTask(function () {
          callback(value)
        })
        return void 0
      } else {
        return value
      }
    }
    let editLength = 1
    let maxEditLength = oldTokens.length + newTokens.length
    if (options.maxEditLength != null) {
      maxEditLength = Math.min(maxEditLength, options.maxEditLength)
    }
    const maxExecutionTime = (_a = options.timeout) !== null && _a !== void 0 ? _a : Infinity
    const abortAfterTimestamp = Date.now() + maxExecutionTime
    const oldNormalizedAll = oldTokens.map((token) => this.normalizeToken(token, options)),
      newNormalizedAll = newTokens.map((token) => this.normalizeToken(token, options))
    const plan = this.buildDiscardPlan(oldTokens, newTokens, oldNormalizedAll, newNormalizedAll, options)
    const oldNormalized = plan ? plan.discard.oldSkNorm : oldNormalizedAll
    const newNormalized = plan ? plan.discard.newSkNorm : newNormalizedAll
    const newLen = newNormalized.length,
      oldLen = oldNormalized.length
    if (plan) {
      maxEditLength -= plan.discard.discardedOld + plan.discard.discardedNew
    }
    if (maxEditLength < 0) {
      if (callback) {
        enqueueTask(function () {
          callback(void 0)
        })
      }
      return void 0
    }
    const initialPath = { oldPos: -1, lastComponent: void 0 }
    let newPos = this.extractCommon(initialPath, newNormalized, oldNormalized, 0, options)
    if (initialPath.oldPos + 1 >= oldLen && newPos + 1 >= newLen) {
      return done(initialPath.lastComponent)
    }
    const offset = newLen + 1
    const bestPath = new Array(oldLen + newLen + 3)
    bestPath[offset] = initialPath
    let minDiagonalToConsider = -Infinity,
      maxDiagonalToConsider = Infinity
    if (initialPath.oldPos + 1 >= oldLen) {
      maxDiagonalToConsider = -1
    }
    if (newPos + 1 >= newLen) {
      minDiagonalToConsider = 1
    }
    const execEditLength = () => {
      for (
        let k = Math.max(minDiagonalToConsider, -editLength);
        k <= Math.min(maxDiagonalToConsider, editLength);
        k += 2
      ) {
        let basePath
        const removePath = bestPath[offset + k - 1],
          addPath = bestPath[offset + k + 1]
        if (removePath) {
          bestPath[offset + k - 1] = void 0
        }
        const canAdd = addPath && addPath.oldPos - k < newLen
        const canRemove = removePath && removePath.oldPos + 1 < oldLen
        if (!canAdd && !canRemove) {
          bestPath[offset + k] = void 0
          continue
        }
        if (!canRemove || (canAdd && removePath.oldPos < addPath.oldPos)) {
          basePath = this.addToPath(addPath, true, false, 0, options)
        } else {
          basePath = this.addToPath(removePath, false, true, 1, options)
        }
        newPos = this.extractCommon(basePath, newNormalized, oldNormalized, k, options)
        if (basePath.oldPos + 1 >= oldLen && newPos + 1 >= newLen) {
          return done(basePath.lastComponent) || true
        } else {
          bestPath[offset + k] = basePath
          if (basePath.oldPos + 1 >= oldLen) {
            maxDiagonalToConsider = Math.min(maxDiagonalToConsider, k - 1)
          }
          if (newPos + 1 >= newLen) {
            minDiagonalToConsider = Math.max(minDiagonalToConsider, k + 1)
          }
        }
      }
      editLength++
    }
    if (callback) {
      ;(function exec() {
        enqueueTask(function () {
          if (editLength > maxEditLength || Date.now() > abortAfterTimestamp) {
            return callback(void 0)
          }
          if (!execEditLength()) {
            exec()
          }
        })
      })()
    } else {
      while (editLength <= maxEditLength && Date.now() <= abortAfterTimestamp) {
        const ret = execEditLength()
        if (ret) {
          return ret
        }
      }
    }
  }
  addToPath(path, added, removed, oldPosInc, options) {
    const last = path.lastComponent
    if (last && !options.oneChangePerToken && last.added === added && last.removed === removed) {
      return {
        oldPos: path.oldPos + oldPosInc,
        lastComponent: { count: last.count + 1, added, removed, previousComponent: last.previousComponent },
      }
    } else {
      return {
        oldPos: path.oldPos + oldPosInc,
        lastComponent: { count: 1, added, removed, previousComponent: last },
      }
    }
  }
  extractCommon(basePath, newTokens, oldTokens, k, options) {
    const newLen = newTokens.length,
      oldLen = oldTokens.length
    let oldPos = basePath.oldPos,
      newPos = oldPos - k,
      commonCount = 0
    while (
      newPos + 1 < newLen &&
      oldPos + 1 < oldLen &&
      this.equals(oldTokens[oldPos + 1], newTokens[newPos + 1], options)
    ) {
      newPos++
      oldPos++
      commonCount++
      if (options.oneChangePerToken) {
        basePath.lastComponent = {
          count: 1,
          previousComponent: basePath.lastComponent,
          added: false,
          removed: false,
        }
      }
    }
    if (commonCount && !options.oneChangePerToken) {
      basePath.lastComponent = {
        count: commonCount,
        previousComponent: basePath.lastComponent,
        added: false,
        removed: false,
      }
    }
    basePath.oldPos = oldPos
    return newPos
  }
  // Receives tokens that have already been through normalizeToken().
  equals(left, right, options) {
    if (options.comparator) {
      return options.comparator(left, right)
    } else {
      return left === right
    }
  }
  // Maps a token to the form it should be compared in (e.g. lowercased). Called once per token up
  // front, rather than on every call to equals(), which the diff loop makes many times per token.
  // Subclasses that override this should build on super.normalizeToken() so that ignoreCase keeps
  // working.
  normalizeToken(token, options) {
    if (options.ignoreCase && typeof token === "string") {
      return token.toLowerCase()
    }
    return token
  }
  /**
   * Builds a DiscardPlan by first cutting the maximal common prefix, then collecting the distinct
   * (normalized) token values on both sides of the rump and dropping every token whose value
   * does not occur on the other side, unless a custom comparator was passed or equals was
   * overridden. NaN is a special case that is dropped.
   *
   * (Note that our default equals() method just uses `===`, which is ALMOST an equivalence
   * relation except when one operand is NaN, in which case it always returns false, and is also
   * identical to the notion of equality used by `Set`s for all values except NaN. Thus under our
   * default notion of token equality, NaN tokens are never equal to anything, including other NaN
   * tokens, so ALWAYS represent insertions or deletions. Really this is a fairly silly special
   * case that is unlikely to come up, but we handle it just in case somebody calls diffArrays with
   * an array with NaN in it.)
   *
   * Returns undefined - and leaves the caller running the plain, unoptimised algorithm - if a
   * custom `comparator` was passed or `equals` is overridden by a subclass, since then we can't
   * collect each side's items in a Set to determine which items are unique to one side (as the
   * set's notion of equality may differ from the comparator's).
   */
  buildDiscardPlan(oldTokens, newTokens, oldNormalized, newNormalized, options) {
    if (options.comparator) {
      return void 0
    }
    if (this.equals !== _Diff.prototype.equals) {
      return void 0
    }
    const minLen = Math.min(oldNormalized.length, newNormalized.length)
    let prefixLen = 0
    while (prefixLen < minLen && oldNormalized[prefixLen] === newNormalized[prefixLen]) {
      prefixLen++
    }
    const oldValues = /* @__PURE__ */ new Set()
    for (let i = prefixLen; i < oldNormalized.length; i++) {
      oldValues.add(oldNormalized[i])
    }
    const newValues = /* @__PURE__ */ new Set()
    for (let i = prefixLen; i < newNormalized.length; i++) {
      newValues.add(newNormalized[i])
    }
    function buildSkeleton(norm, otherValues) {
      const skNorm = []
      const skToOrig = []
      for (let i = prefixLen; i < norm.length; i++) {
        if (!Number.isNaN(norm[i]) && otherValues.has(norm[i])) {
          skNorm.push(norm[i])
          skToOrig.push(i)
        }
      }
      return { skNorm, skToOrig }
    }
    const oldS = buildSkeleton(oldNormalized, newValues)
    const newS = buildSkeleton(newNormalized, oldValues)
    return {
      prefixLen,
      discard: {
        oldSkNorm: oldS.skNorm,
        newSkNorm: newS.skNorm,
        oldSkToOrig: oldS.skToOrig,
        newSkToOrig: newS.skToOrig,
        discardedOld: oldNormalized.length - prefixLen - oldS.skNorm.length,
        discardedNew: newNormalized.length - prefixLen - newS.skNorm.length,
      },
    }
  }
  /**
   * Reinstates both the common prefix and unique-to-one-side tokens dropped by buildDiscardPlan
   * into the main loop's output. Both `components` and the return value are in output order.
   */
  expandDiscarded(components, plan, options) {
    const { prefixLen, discard } = plan
    const endOld = prefixLen + discard.discardedOld + discard.oldSkNorm.length
    const endNew = prefixLen + discard.discardedNew + discard.newSkNorm.length
    const out = []
    function emit(count, added, removed) {
      if (options.oneChangePerToken) {
        for (let i = 0; i < count; i++) {
          out.push({ added, removed, count: 1 })
        }
      } else if (count) {
        out.push({ added, removed, count })
      }
    }
    emit(prefixLen, false, false)
    let skOld = 0,
      skNew = 0
    let oldGapStart = prefixLen,
      newGapStart = prefixLen
    for (const component of components) {
      if (component.added) {
        skNew += component.count
      } else if (component.removed) {
        skOld += component.count
      } else {
        let equalCount = 0
        for (let i = 0; i < component.count; i++) {
          const oldGapEnd = discard.oldSkToOrig[skOld++]
          const newGapEnd = discard.newSkToOrig[skNew++]
          if (oldGapEnd !== oldGapStart || newGapEnd !== newGapStart) {
            emit(equalCount, false, false)
            equalCount = 0
            emit(oldGapEnd - oldGapStart, false, true)
            emit(newGapEnd - newGapStart, true, false)
          }
          equalCount++
          oldGapStart = oldGapEnd + 1
          newGapStart = newGapEnd + 1
        }
        emit(equalCount, false, false)
      }
    }
    emit(endOld - oldGapStart, false, true)
    emit(endNew - newGapStart, true, false)
    return out
  }
  removeEmpty(array) {
    const ret = []
    for (let i = 0; i < array.length; i++) {
      if (array[i]) {
        ret.push(array[i])
      }
    }
    return ret
  }
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  castInput(value, options) {
    return value
  }
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  tokenize(value, options) {
    return Array.from(value)
  }
  join(chars) {
    return chars.join("")
  }
  postProcess(changeObjects, options) {
    return changeObjects
  }
  get useLongestToken() {
    return false
  }
  buildValues(components, newTokens, oldTokens) {
    const componentLen = components.length
    let componentPos = 0,
      newPos = 0,
      oldPos = 0
    for (; componentPos < componentLen; componentPos++) {
      const component = components[componentPos]
      if (!component.removed) {
        if (!component.added && this.useLongestToken) {
          let value = newTokens.slice(newPos, newPos + component.count)
          value = value.map(function (value2, i) {
            const oldValue = oldTokens[oldPos + i]
            return oldValue.length > value2.length ? oldValue : value2
          })
          component.value = this.join(value)
        } else {
          component.value = this.join(newTokens.slice(newPos, newPos + component.count))
        }
        newPos += component.count
        if (!component.added) {
          oldPos += component.count
        }
      } else {
        component.value = this.join(oldTokens.slice(oldPos, oldPos + component.count))
        oldPos += component.count
      }
    }
    return components
  }
}

// node_modules/diff/libesm/diff/character.js
var CharacterDiff = class extends Diff {}
var characterDiff = new CharacterDiff()
function diffChars(oldStr, newStr, options) {
  return characterDiff.diff(oldStr, newStr, options)
}

// node_modules/diff/libesm/diff/line.js
var LineDiff = class extends Diff {
  constructor() {
    super(...arguments)
    this.tokenize = tokenize
  }
  normalizeToken(token, options) {
    token = super.normalizeToken(token, options)
    if (options.ignoreWhitespace) {
      if (!options.newlineIsToken || !token.includes("\n")) {
        token = token.trim()
      }
    } else if (options.ignoreNewlineAtEof && !options.newlineIsToken) {
      if (token.endsWith("\n")) {
        token = token.slice(0, -1)
      }
    }
    return token
  }
}
var lineDiff = new LineDiff()
function diffLines(oldStr, newStr, options) {
  return lineDiff.diff(oldStr, newStr, options)
}
function tokenize(value, options) {
  if (options.stripTrailingCr) {
    value = value.replace(/\r\n/g, "\n")
  }
  if (options.newlineIsToken) {
    const tokens = value.split(/(\n|\r\n)/)
    if (!tokens[tokens.length - 1]) {
      tokens.pop()
    }
    return tokens
  }
  return value.match(/.*?\n|.+$/gs) || []
}
export { diffChars, diffLines }
