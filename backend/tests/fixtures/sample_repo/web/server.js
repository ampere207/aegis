// Intentionally vulnerable Express app used by Aegis tests. Do not deploy.
const express = require('express')
const { exec } = require('child_process')
const app = express()

function requireAuth(req, res, next) { next() }

async function search(req, res) {
  const rows = await db.query(`SELECT * FROM items WHERE name = '${req.query.q}'`)
  res.json(rows)
}

function runReport(req, res) {
  exec('report ' + req.body.name)
}

app.get('/search', search)
app.post('/admin/report', requireAuth, runReport)
app.listen(3000)
