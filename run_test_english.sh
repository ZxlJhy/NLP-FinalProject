#!/bin/bash
# Script to run the English output test

echo "=========================================="
echo "English Output Test Script"
echo "=========================================="
echo ""

# Check if Flask app is running
if ! curl -s http://localhost:5000/api/status > /dev/null 2>&1; then
    echo "⚠️  Flask app is not running. Starting it in background..."
    cd /root/hku/nlp-11-14/hku-course-nlp-final-project
    python run_web.py > /tmp/flask_test.log 2>&1 &
    FLASK_PID=$!
    echo "Flask app started with PID: $FLASK_PID"
    echo "Waiting for Flask to start..."
    sleep 5
    
    # Check if it started successfully
    if ! curl -s http://localhost:5000/api/status > /dev/null 2>&1; then
        echo "❌ Failed to start Flask app"
        exit 1
    fi
    echo "✅ Flask app is running"
    echo ""
    
    # Run test
    python test_english_output.py
    TEST_EXIT_CODE=$?
    
    # Stop Flask
    echo ""
    echo "Stopping Flask app (PID: $FLASK_PID)..."
    kill $FLASK_PID 2>/dev/null
    wait $FLASK_PID 2>/dev/null
    echo "✅ Flask app stopped"
    
    exit $TEST_EXIT_CODE
else
    echo "✅ Flask app is already running"
    echo ""
    cd /root/hku/nlp-11-14/hku-course-nlp-final-project
    python test_english_output.py
    exit $?
fi
