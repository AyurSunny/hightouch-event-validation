pipeline {
    agent {
        node {
            label 'your-jenkins-agent-label'
            }
        }

    parameters {
            choice(name: 'VALIDATION_TYPE', choices: ['API', 'S3'], description: 'Choose validation type: API (last 100 events) or S3 (historical data)')
            string(name: 'ACCOUNT_GUID', defaultValue: '', description: '[S3 Only] Account GUID to search for (will be SHA256 hashed)')
            choice(name: 'PLATFORM', choices: ['both', 'ios', 'android'], description: '[S3 Only] Which platform events to validate')
            string(name: 'DAYS_BACK', defaultValue: '0', description: '[S3 Only] Days to look back (0=today, 1=today+yesterday, 7=last week)')
            string(name: 'MAX_FILES_PER_DAY', defaultValue: '0', description: '[S3 Only] Max files per day (0=all, useful for limiting large datasets)')
        }

    stages {
        stage('Clean Workspace') {
            steps {
                cleanWs() // Automatically cleans the workspace
            }
        }

        stage('hightouch-event-validation git repo') {
            steps {
                dir('') {
                     git credentialsId: 'your-github-credentials-id', url: 'https://github.com/your-org/hightouch-event-validation.git', branch: 'main'
                }
            }
        }

        stage('Build Docker Image') {
            steps {
                script {
                    docker.build('jmeter:latest', '.')
                }
            }
        }

        stage('Fetch S3 Events') {
            when {
                expression { params.VALIDATION_TYPE == 'S3' }
            }
            steps {
                script {
                    // Validate required parameters for S3
                    if (params.ACCOUNT_GUID == '') {
                        error("ACCOUNT_GUID parameter is required for S3 validation")
                    }

                    withCredentials([[
                        $class: 'AmazonWebServicesCredentialsBinding',
                        credentialsId: 'your-aws-credentials-id',
                        accessKeyVariable: 'AWS_ACCESS_KEY_ID',
                        secretKeyVariable: 'AWS_SECRET_ACCESS_KEY'
                    ]]) {
                        sh '''
                            echo "=========================================="
                            echo "Fetching events from S3..."
                            echo "=========================================="

                            docker run --rm \
                            --entrypoint python3 \
                            -v "$PWD":/workspace \
                            -w /workspace \
                            -e AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID}" \
                            -e AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY}" \
                            jmeter:latest \
                            python/s3-event-fetcher.py \
                                --account-guid "${ACCOUNT_GUID}" \
                                --platform "${PLATFORM}" \
                                --days-back ${DAYS_BACK} \
                                --max-files-per-day ${MAX_FILES_PER_DAY} \
                                --output filtered-events.json \
                                --verbose

                            echo "=========================================="
                            echo "S3 events fetched successfully!"
                            echo "=========================================="
                        '''
                    }
                }
            }
        }

        stage('Run JMeter Tests') {
            steps {
                script {
                    // Determine which JMX file to use
                    def jmxFile = params.VALIDATION_TYPE == 'S3' ?
                        'jmeter/s3-event-validation.jmx' :
                        'jmeter/hightouch-event-validation.jmx'

                    def reportName = params.VALIDATION_TYPE == 'S3' ?
                        's3-validation-report' :
                        'hightouch-event-validation-report'

                    sh """
                        mkdir -p results Reports

                        echo "=========================================="
                        echo "Running ${params.VALIDATION_TYPE} Validation..."
                        echo "JMX File: ${jmxFile}"
                        echo "=========================================="

                        docker run --rm \
                        -v "\$PWD":/workspace \
                        -w /workspace \
                        jmeter:latest \
                        -n \
                        -t ${jmxFile} \
                        -l results/${reportName}-results.jtl \
                        -j jmeter.log \
                        -e -o Reports/${reportName}

                        # Wrap jmeter.log into a simple HTML file for PublishHTML
                        mkdir -p Reports/jmeter-log
                        echo '<html><body><pre>' > Reports/jmeter-log/index.html
                        sed 's/&/&amp;/g; s/</&lt;/g; s/>/&gt;/g' jmeter.log >> Reports/jmeter-log/index.html
                        echo '</pre></body></html>' >> Reports/jmeter-log/index.html
                    """
                }
            }
        }

        stage('Archive Results') {
            steps {
                script {
                    // Archive the JMeter result files
                    archiveArtifacts artifacts: 'results/*.jtl,jmeter.log,Reports/**', allowEmptyArchive: true

                    // Archive S3 filtered events if exists
                    if (params.VALIDATION_TYPE == 'S3') {
                        archiveArtifacts artifacts: 'filtered-events.json', allowEmptyArchive: true
                    }
                }
            }
        }

        stage('Publish Reports') {
            steps {
                script {
                    def reportName = params.VALIDATION_TYPE == 'S3' ?
                        's3-validation-report' :
                        'hightouch-event-validation-report'

                    def reportTitle = params.VALIDATION_TYPE == 'S3' ?
                        'S3 Event Validation JMeter Report' :
                        'HighTouch API Validation JMeter Report'

                    // Publish the HTML report generated by JMeter
                    publishHTML([
                        allowMissing: false,
                        alwaysLinkToLastBuild: true,
                        keepAll: true,
                        reportDir: "Reports/${reportName}",
                        reportFiles: 'index.html',
                        reportName: reportTitle
                    ])

                    // Publish the JMeter log wrapped as HTML
                    publishHTML([
                        allowMissing: true,
                        alwaysLinkToLastBuild: true,
                        keepAll: true,
                        reportDir: 'Reports/jmeter-log',
                        reportFiles: 'index.html',
                        reportName: 'JMeter Log'
                    ])
                }
            }
        }
    }
}